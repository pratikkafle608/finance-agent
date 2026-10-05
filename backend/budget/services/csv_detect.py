"""Works out the layout of an arbitrary bank CSV export.

Banks disagree on nearly everything: encoding, delimiter, preamble lines
above the header, column names (or no header at all), day/month order,
decimal commas, and whether money going out is a negative number, a separate
Debit column or a DR/CR indicator. `detect_layout` reads the file, finds the
header (if any) and maps columns to roles using both header names and what
the cells actually contain, so the importer can treat every export the same.
"""

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

PROFILE_ROWS = 200
HEADER_SEARCH_ROWS = 30
_DELIMITERS = [",", ";", "\t", "|"]
EMPTY_VALUES = {"", "-", "--", "n/a", "na", "null", "none"}

# Order matters: when several formats fit a column equally well the earlier
# one wins, so ISO beats US beats day-first for ambiguous dates like 03/04/2026.
DATE_FORMATS = [
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d",
    "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y",
    "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y",
    "%d %b %Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %y", "%d %B %Y", "%d-%B-%Y", "%d %B, %Y",
    "%b %d %Y", "%b %d, %Y", "%B %d %Y", "%B %d, %Y", "%b-%d-%Y",
    "%a %d %b %Y", "%a, %d %b %Y", "%a %b %d %Y",
]  # fmt: skip

_DATE_WORDS = {
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "mon", "tue", "wed", "thu", "fri", "sat", "sun",
}  # fmt: skip
_TIME_RE = re.compile(
    r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,]\d+)?)?(?:\s*([ap])\.?m\.?)?(?![\d:])", re.IGNORECASE
)
_TZ_RE = re.compile(r"^\s*(?:Z|UTC|GMT|[+-]\d{2}:?\d{2})", re.IGNORECASE)
_CURRENCY_RE = re.compile(r"[$€£¥₹₩₽₺₪฿]|(?<![A-Za-z])(?:USD|EUR|GBP|CAD|AUD|NZD|INR|NPR|JPY|CHF|MXN|Rs)(?![A-Za-z])\.?", re.IGNORECASE)

# "Payment" is deliberately absent: it's money in on a card statement but
# money out on a checking account.
_NEGATIVE_INDICATORS = {
    "debit", "dr", "d", "withdrawal", "out", "outflow", "expense", "sent", "paid", "purchase", "sale", "fee",
    "interest", "interest charge",
}  # fmt: skip
_POSITIVE_INDICATORS = {
    "credit", "cr", "c", "deposit", "in", "inflow", "income", "received", "refund", "return", "rewards credit",
    "cash back", "cashback",
}  # fmt: skip

_HEADER_DATE = {"date", "datetime", "timestamp", "posted", "booked", "day"}
_HEADER_PRIMARY_DATE = {"transaction", "trans", "txn", "trade", "purchase", "booking", "started", "activity"}
_HEADER_DESCRIPTION = {"description", "desc", "details", "detail", "narrative", "narration", "particulars"}
_HEADER_PARTY = {"payee", "merchant", "name", "counterparty", "beneficiary", "vendor", "recipient", "store"}
_HEADER_NOTE = {"memo", "remarks", "remark", "notes", "note", "reference", "info", "text", "purpose"}
_HEADER_AMOUNT = {"amount", "amt", "value", "sum"}
_HEADER_DEBIT = {"debit", "debits", "withdrawal", "withdrawals", "withdrawn", "outflow", "outgoing", "out", "spent", "dr"}
_HEADER_CREDIT = {"credit", "credits", "deposit", "deposits", "inflow", "incoming", "in", "received", "cr"}
_HEADER_INDICATOR = {"type", "indicator", "direction", "sign"}


class CsvFormatError(ValueError):
    """The file can't be read as a transaction export at all."""


# --- cell values -----------------------------------------------------------


def is_empty(value: str) -> bool:
    return value.strip().lower() in EMPTY_VALUES


def split_datetime(raw: str) -> tuple[str, time | None]:
    """Separates a time of day ("14:05", "2:05 PM", ISO "T14:05:00Z") from
    the date text around it."""
    text = re.sub(r"(\d)T(\d)", r"\1 \2", raw.strip())
    match = _TIME_RE.search(text)
    if not match:
        return text, None
    hour, minute, second = int(match[1]), int(match[2]), int(match[3] or 0)
    meridiem = (match[4] or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return text, None
        hour = hour % 12 + (12 if meridiem == "p" else 0)
    if hour > 23 or minute > 59 or second > 59:
        return text, None
    rest = _TZ_RE.sub("", text[match.end() :])
    date_part = re.sub(r"\s+at$", "", (text[: match.start()] + " " + rest).strip(" ,@"), flags=re.IGNORECASE)
    return date_part.strip(" ,"), time(hour, minute, second)


def _normalize_date_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,")
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text, flags=re.IGNORECASE)
    return re.sub(r"\bsept\b", "Sep", text, flags=re.IGNORECASE)


def _could_be_date(text: str) -> bool:
    if not text or len(text) > 40 or not re.search(r"\d", text):
        return False
    return all(word.lower()[:3] in _DATE_WORDS for word in re.findall(r"[A-Za-z]+", text))


def parse_date(raw: str, formats=DATE_FORMATS) -> date | None:
    """Parses the date part of a cell (any time of day is ignored)."""
    text = _normalize_date_text(split_datetime(raw)[0])
    if not _could_be_date(text):
        return None
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if 1970 <= parsed.year <= 2100:
            return parsed
    return None


def parse_time(raw: str) -> time | None:
    return split_datetime(raw)[1]


def rank_date_formats(values: list[str]) -> list[str]:
    """DATE_FORMATS reordered so the formats that fit most of this column's
    values come first. A single 13/09/2026 settles day-first for the file;
    when every value is ambiguous (01/09/26, 03/09/26) the reading that looks
    like a real statement wins: nothing in the future, rows in date order,
    and dates bunched together rather than scattered across the year.
    """
    texts = [_normalize_date_text(split_datetime(value)[0]) for value in values]
    texts = [text for text in texts if _could_be_date(text)]

    def parsed_with(fmt):
        dates = []
        for text in texts:
            try:
                dates.append(datetime.strptime(text, fmt).date())
            except ValueError:
                pass
        return dates

    parsed = {fmt: parsed_with(fmt) for fmt in DATE_FORMATS}

    def implausibility(dates):
        if not dates:
            return (0, False, 0)
        future = sum(1 for d in dates if d > date.today() + timedelta(days=7))
        in_order = dates in (sorted(dates), sorted(dates, reverse=True))
        return (future, not in_order, (max(dates) - min(dates)).days)

    return sorted(DATE_FORMATS, key=lambda fmt: (-len(parsed[fmt]), implausibility(parsed[fmt])))


def uses_decimal_comma(values: list[str]) -> bool:
    """True for columns written like 1.234,56 / -4,50."""
    comma = sum(1 for value in values if re.search(r",\d{1,2}\)?\s*(?:[A-Za-z]{2})?$", value.strip()))
    dot = sum(1 for value in values if re.search(r"\.\d{1,2}\)?\s*(?:[A-Za-z]{2})?$", value.strip()))
    return comma > dot


def parse_amount(raw: str, decimal_comma: bool = False) -> Decimal | None:
    """Parses '$1,234.56', '(4.50)', '4.50-', '-€4,50', '12.00 DR', '1.234,56'.
    Returns None when the cell isn't a number."""
    text = _CURRENCY_RE.sub("", raw).replace(" ", "").replace(" ", "").replace("'", "")
    if not text:
        return None
    negative = False
    suffix = text[-2:].lower()
    if suffix in ("dr", "cr"):
        negative = suffix == "dr"
        text = text[:-2]
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.startswith(("-", "+")):
        negative, text = negative or text[0] == "-", text[1:]
    elif text.endswith(("-", "+")):
        negative, text = negative or text[-1] == "-", text[:-1]
    if not re.fullmatch(r"[\d.,]*\d[\d.,]*", text):
        return None

    if decimal_comma:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        is_thousands = re.fullmatch(r"\d{1,3}(,\d{3})+", text)
        text = text.replace(",", "") if is_thousands else text.replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    return -amount if negative else amount


def indicator_sign(raw: str) -> int:
    """-1 for 'Debit'/'DR'/'withdrawal'..., +1 for 'Credit'/'CR'..., else 0."""
    word = raw.strip().lower().rstrip(".")
    if word in _NEGATIVE_INDICATORS:
        return -1
    if word in _POSITIVE_INDICATORS:
        return 1
    return 0


# --- reading rows ----------------------------------------------------------


def decode(raw: bytes) -> str:
    if raw.startswith(b"PK\x03\x04") or raw.startswith(b"\xd0\xcf\x11\xe0"):
        raise CsvFormatError("this looks like an Excel workbook; save it as CSV and upload that")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _sniff_delimiter(lines: list[str]) -> str:
    """Picks the delimiter that splits the most lines into the same number
    (>1) of columns; decimal commas in a ';' file don't fool it because they
    don't split every line consistently, and the header has none."""
    best, best_score = ",", (0, 0)
    for delimiter in _DELIMITERS:
        widths = [len(cells) for cells in csv.reader(lines, delimiter=delimiter) if len(cells) > 1]
        if not widths:
            continue
        width, count = Counter(widths).most_common(1)[0]
        if (count, width) > best_score:
            best, best_score = delimiter, (count, width)
    return best


def read_rows(text: str) -> list[tuple[int, list[str]]]:
    """Non-blank rows as (line number, stripped cells)."""
    sample = [line for line in text.splitlines() if line.strip()][:50]
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_sniff_delimiter(sample))
    rows = []
    try:
        for cells in reader:
            cells = [cell.strip() for cell in cells]
            if any(cells):
                rows.append((reader.line_num, cells))
    except csv.Error as exc:
        raise CsvFormatError(f"could not read the file as CSV ({exc})") from exc
    return rows


# --- column roles ----------------------------------------------------------


def _header_words(name: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())


def header_roles(name: str) -> dict[str, int]:
    """Roles a header name suggests, scored 1 (weak hint) to 3 (clear)."""
    words = _header_words(name)
    if not words:
        return {}
    if words & {"balance", "bal"}:
        return {"balance": 3}
    if words & _HEADER_DATE:
        return {"date": 3 if words & _HEADER_PRIMARY_DATE or words == {"date"} else 2}
    if "time" in words:
        return {"time": 3}
    is_debit, is_credit = bool(words & _HEADER_DEBIT), bool(words & _HEADER_CREDIT)
    if is_debit and is_credit:  # "Debit/Credit", "CR/DR": an indicator or a signed amount
        return {"indicator": 2, "amount": 1}
    if words & _HEADER_INDICATOR:
        return {"indicator": 2}
    if is_debit:
        return {"debit": 3}
    if is_credit:
        return {"credit": 3}
    if words & _HEADER_AMOUNT:
        return {"amount": 3}
    if words & _HEADER_DESCRIPTION or words == {"transaction"}:
        return {"description": 3}
    if words & _HEADER_PARTY:
        return {"description": 2, "merchant": 3}
    if words & _HEADER_NOTE:
        return {"description": 1}
    return {}


@dataclass
class ColumnProfile:
    filled: int = 0
    dates: int = 0
    times: int = 0
    numbers: int = 0
    fractional: int = 0  # numbers with cents or a sign: amounts rather than ids
    indicators: int = 0
    texts: int = 0
    total_length: int = 0
    distinct: set = field(default_factory=set)

    def ratio(self, count: int) -> float:
        return count / self.filled if self.filled else 0.0

    def add(self, value: str):
        if is_empty(value):
            return
        self.filled += 1
        self.total_length += len(value)
        self.distinct.add(value)
        date_text, time_of_day = split_datetime(value)
        if time_of_day and not date_text:
            self.times += 1
        elif parse_date(value):
            self.dates += 1
        elif parse_amount(value) is not None:
            self.numbers += 1
            if re.search(r"[.,]\d{1,2}\)?(?:\s*[A-Za-z]{2})?$|^[(+-]|-$", value):
                self.fractional += 1
        elif indicator_sign(value):
            self.indicators += 1
        elif re.search(r"[^\W\d_]", value):
            self.texts += 1

    @property
    def text_score(self) -> float:
        """Favors long, varied free text (descriptions) over short codes."""
        if not self.filled:
            return 0.0
        return self.ratio(self.texts) * (self.total_length / self.filled) * (len(self.distinct) / self.filled)


# Share of a column's filled cells that must look right for it to take a role.
# `named` applies when the header already says what the column is: the bar
# is only there to catch a misleading name, so one fitting cell is enough.
_ROLE_CHECKS = {
    "date": lambda p, named: (p.dates > 0 if named else p.ratio(p.dates) >= 0.6),
    "time": lambda p, named: p.ratio(p.times + p.dates) >= 0.6,
    "amount": lambda p, named: (p.numbers > 0 if named else p.ratio(p.numbers) >= 0.6),
    "debit": lambda p, named: p.filled == 0 or p.ratio(p.numbers) >= 0.6,
    "credit": lambda p, named: p.filled == 0 or p.ratio(p.numbers) >= 0.6,
    "balance": lambda p, named: p.ratio(p.numbers) >= 0.6,
    "indicator": lambda p, named: p.ratio(p.indicators) >= 0.8,
    "description": lambda p, named: p.ratio(p.texts) >= 0.3,
    "merchant": lambda p, named: p.ratio(p.texts) >= 0.3,
}
_ROLE_ORDER = ["date", "time", "debit", "credit", "amount", "balance", "indicator", "description", "merchant"]


@dataclass
class Layout:
    headers: list[str]
    rows: list[tuple[int, list[str]]]
    columns: dict[str, int]
    description_fallbacks: list[int] = field(default_factory=list)
    date_formats: list[str] = field(default_factory=lambda: list(DATE_FORMATS))
    decimal_comma: dict[int, bool] = field(default_factory=dict)

    def cell(self, cells: list[str], role: str) -> str:
        index = self.columns.get(role)
        if index is None or index >= len(cells) or is_empty(cells[index]):
            return ""
        return cells[index]

    def amount(self, cells: list[str], role: str) -> Decimal | None:
        value = self.cell(cells, role)
        return parse_amount(value, self.decimal_comma.get(self.columns[role], False)) if value else None

    def describe(self) -> dict[str, str]:
        return {role: self.headers[index] for role, index in self.columns.items() if role != "balance"}


def _find_header(rows) -> int | None:
    best, best_hits = None, 1
    for position, (_, cells) in enumerate(rows[:HEADER_SEARCH_ROWS]):
        if any(parse_date(cell) or parse_amount(cell) is not None for cell in cells if cell):
            continue
        hits = sum(1 for cell in cells if header_roles(cell))
        if hits > best_hits:
            best, best_hits = position, hits
    return best


def _is_balance(layout_rows, amount_col, balance_col, decimal_comma) -> bool:
    """A running balance changes by exactly the amount on each row."""

    def values(cells):
        if max(amount_col, balance_col) >= len(cells):
            return None, None
        return (
            parse_amount(cells[amount_col], decimal_comma.get(amount_col, False)),
            parse_amount(cells[balance_col], decimal_comma.get(balance_col, False)),
        )

    pairs = [values(cells) for _, cells in layout_rows[:PROFILE_ROWS]]
    hits = total = 0
    for (a0, b0), (a1, b1) in zip(pairs, pairs[1:]):
        if None in (a0, b0, a1, b1):
            continue
        total += 1
        hits += abs(b1 - b0) in (abs(a0), abs(a1))
    return total >= 2 and hits / total >= 0.7


def _are_complementary(rows, first, second) -> bool:
    """Debit/credit pairs: each row fills exactly one of the two."""
    sample = [cells for _, cells in rows[:PROFILE_ROWS] if max(first, second) < len(cells)]
    one_filled = sum(1 for cells in sample if is_empty(cells[first]) != is_empty(cells[second]))
    return bool(sample) and one_filled / len(sample) >= 0.9


def _assign_from_headers(headers, profiles) -> dict[str, int]:
    columns: dict[str, int] = {}
    for role in _ROLE_ORDER:
        candidates = [
            (score, -index)
            for index, header in enumerate(headers)
            if index not in columns.values()
            and (score := header_roles(header).get(role))
            and _ROLE_CHECKS[role](profiles[index], True)
        ]
        if candidates:
            columns[role] = -max(candidates)[1]
    if "amount" in columns and ("debit" in columns or "credit" in columns):
        del columns["amount"]
    return columns


def _assign_from_content(columns, headers, profiles, rows, decimal_comma):
    free = [index for index in range(len(headers)) if index not in columns.values()]
    unnamed = [index for index in free if not header_roles(headers[index])]

    if "date" not in columns:
        dated = [index for index in free if profiles[index].ratio(profiles[index].dates) >= 0.6]
        if dated:
            columns["date"] = max(dated, key=lambda index: profiles[index].dates)
            free.remove(columns["date"])

    if "time" not in columns:
        timed = [index for index in free if profiles[index].ratio(profiles[index].times) >= 0.8]
        if timed:
            columns["time"] = timed[0]
            free.remove(columns["time"])

    has_amount = any(role in columns for role in ("amount", "debit", "credit"))
    numeric = [index for index in unnamed if index in free and _ROLE_CHECKS["amount"](profiles[index], False)]
    if not has_amount and numeric:
        pair = next(
            ((a, b) for a, b in zip(numeric, numeric[1:]) if _are_complementary(rows, a, b)),
            None,
        )
        if pair:
            columns["debit"], columns["credit"] = pair
        else:
            amount = next(
                (a for a in numeric for b in numeric if a != b and _is_balance(rows, a, b, decimal_comma)), None
            )
            if amount is None:
                amount = max(numeric, key=lambda index: (profiles[index].ratio(profiles[index].fractional), -index))
            columns["amount"] = amount
        free = [index for index in free if index not in columns.values()]

    if "description" not in columns:
        texty = [index for index in free if profiles[index].ratio(profiles[index].texts) >= 0.5]
        if texty:
            columns["description"] = max(texty, key=lambda index: profiles[index].text_score)


def detect_layout(raw: bytes) -> Layout:
    rows = read_rows(decode(raw))
    if not rows:
        raise CsvFormatError("the file is empty")

    header_at = _find_header(rows)
    header_cells = None
    if header_at is not None:
        header_cells = rows[header_at][1]
        headers, data = header_cells, rows[header_at + 1 :]
    else:
        # No recognizable header: data starts at the first row holding a
        # date; a row just above it is kept as column names for display.
        start = next((i for i, (_, cells) in enumerate(rows) if any(parse_date(c) for c in cells)), len(rows))
        data = rows[start:]
        headers = rows[start - 1][1] if start else []
    if not data:
        raise CsvFormatError("no transaction rows found")

    width = max(len(headers), Counter(len(cells) for _, cells in data).most_common(1)[0][0])
    headers = [
        (headers[i] if i < len(headers) and headers[i] else f"column {i + 1}") for i in range(width)
    ]
    # Some exports repeat the header on every "page"; those aren't transactions.
    data = [(line, cells + [""] * (width - len(cells))) for line, cells in data if cells != header_cells]

    sample = [cells for _, cells in data[:PROFILE_ROWS]]
    profiles = [ColumnProfile() for _ in range(width)]
    for cells in sample:
        for index, value in enumerate(cells[:width]):
            profiles[index].add(value)
    decimal_comma = {index: uses_decimal_comma([cells[index] for cells in sample]) for index in range(width)}

    columns = _assign_from_headers(headers, profiles)
    _assign_from_content(columns, headers, profiles, data, decimal_comma)

    if "date" not in columns:
        raise CsvFormatError("could not find a date column")
    if not any(role in columns for role in ("amount", "debit", "credit")):
        raise CsvFormatError("could not find an amount column")
    if "description" not in columns:
        raise CsvFormatError("could not find a description column")

    fallbacks = [
        index
        for index, header in enumerate(headers)
        if index not in columns.values() and "description" in header_roles(header)
    ]
    return Layout(
        headers=headers,
        rows=data,
        columns=columns,
        description_fallbacks=fallbacks,
        date_formats=rank_date_formats([cells[columns["date"]] for cells in sample]),
        decimal_comma=decimal_comma,
    )
