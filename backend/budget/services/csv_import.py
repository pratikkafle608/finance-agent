import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from accounts.models import Account

from ..models import Transaction
from .categorization import Categorizer
from .csv_detect import CsvFormatError, Layout, detect_layout, indicator_sign, parse_time

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_REPORTED_ERRORS = 100
_CENT = Decimal("0.01")
_MAX_AMOUNT = Decimal(10) ** 10  # Transaction.amount holds 10 digits before the point


@dataclass
class ImportResult:
    created: int = 0
    duplicates: int = 0
    categorized: int = 0
    skipped: int = 0
    errors: list = field(default_factory=list)
    # role -> header the importer read it from, so the user can check the guess
    columns: dict = field(default_factory=dict)

    def skip(self, message: str):
        self.skipped += 1
        if len(self.errors) < MAX_REPORTED_ERRORS:
            self.errors.append(message)


@dataclass
class ParsedRow:
    date: date
    time: time | None
    description: str
    merchant: str
    amount: Decimal


def _compute_import_hash(account_id, transaction_date, description, amount, occurrence=0) -> str:
    """Identifies a CSV row across re-imports. `occurrence` counts identical
    rows earlier in the same file (two same-day coffees are two real
    purchases); it's omitted for the first so earlier imports' hashes match.
    """
    raw = f"{account_id}|{transaction_date}|{description}|{amount}"
    if occurrence:
        raw += f"|{occurrence}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _debits_are_negative(layout: Layout) -> bool:
    """Some banks write debits as negatives, some as positives. Whichever is
    rarer in the column is a reversal, like a refund in a list of costs."""
    if "debit" not in layout.columns:
        return False
    values = [value for _, cells in layout.rows if (value := layout.amount(cells, "debit"))]
    return sum(1 for value in values if value < 0) > len(values) / 2


def _spent(layout: Layout, cells: list[str]) -> Decimal | None:
    """The debit column, as a full cost: times the quantity when it's a unit
    price, plus the overhead when that has its own column."""
    debit = layout.amount(cells, "debit")
    if debit is not None and "quantity" in layout.columns:
        quantity = layout.amount(cells, "quantity")
        debit *= 1 if quantity is None else quantity
    overhead = layout.amount(cells, "overhead")
    if overhead is None:
        return debit
    return overhead + (debit or 0)


def _raw_amount(layout: Layout, cells: list[str], debits_negative: bool) -> Decimal | None:
    """The amount as the file writes it, before any sign convention."""
    if "amount" in layout.columns:
        return layout.amount(cells, "amount")
    debit, credit = _spent(layout, cells), layout.amount(cells, "credit")
    if debit is None and credit is None:
        return None
    debit = debit or Decimal("0")
    return abs(credit or Decimal("0")) - (-debit if debits_negative else debit)


def _sign_convention(layout: Layout, account, debits_negative: bool) -> int | None:
    """How to read the file's signs: 1 keeps them, -1 flips them (card
    statements and expense lists write spending as positive), None means amounts are unsigned
    and each row's indicator decides.

    A Type column only covers the values we know ("Purchase", not
    "Interest"), so rather than trusting it row by row it's used to learn
    which way the whole file leans.
    """
    amounts = [
        (amount, indicator_sign(layout.cell(cells, "indicator")))
        for _, cells in layout.rows
        if (amount := _raw_amount(layout, cells, debits_negative))
    ]
    one_sided = not any(amount < 0 for amount, _ in amounts) or not any(amount > 0 for amount, _ in amounts)
    if one_sided and "indicator" in layout.columns:
        return None
    if "indicator" in layout.columns:
        agree = sum(1 for amount, sign in amounts if amount * sign > 0)
        disagree = sum(1 for amount, sign in amounts if amount * sign < 0)
        return -1 if disagree > agree else 1
    # A mention of expenses in any header explains a file of only positive
    # amounts; with both signs present the column naming each row must say it.
    spending = account.account_type == Account.AccountType.CREDIT_CARD or layout.lists_expenses(
        None if one_sided else "description"
    )
    if "amount" in layout.columns and spending:
        positive = sum(1 for amount, _ in amounts if amount > 0)
        return -1 if positive > len(amounts) / 2 else 1
    return 1


def _row_amount(layout: Layout, cells: list[str], convention: int | None, debits_negative: bool) -> Decimal | None:
    amount = _raw_amount(layout, cells, debits_negative)
    if amount is None:
        return None
    if convention is not None:
        return amount * convention
    sign = indicator_sign(layout.cell(cells, "indicator"))
    return abs(amount) * sign if sign else amount


def _parse_row(layout: Layout, cells: list[str], convention: int | None, debits_negative: bool) -> ParsedRow | str:
    """The row as a transaction, or the reason it can't be one."""
    raw_date = layout.cell(cells, "date")
    description = layout.cell(cells, "description") or next(
        (cells[index] for index in layout.description_fallbacks if cells[index]), ""
    )
    transaction_date = layout.row_date(cells) if raw_date else None
    if not transaction_date or not description:
        return "missing or invalid date or description"

    amount = _row_amount(layout, cells, convention, debits_negative)
    if amount is None:
        return "invalid amount"
    if abs(amount) >= _MAX_AMOUNT:
        return "amount is too large"

    return ParsedRow(
        date=transaction_date,
        time=parse_time(layout.cell(cells, "time")) or parse_time(raw_date),
        description=description,
        merchant=layout.cell(cells, "merchant"),
        amount=amount,
    )


def import_transactions_csv(account, file_obj) -> ImportResult:
    """Imports a bank-exported CSV in whatever layout the bank uses (see
    csv_detect) into Transaction rows, deduping re-imports and applying the
    categorizer (rules, merchant history, keyword catalog, learned model) to
    each new row.
    """
    result = ImportResult()
    raw = file_obj.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        result.errors.append(f"file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        return result
    try:
        layout = detect_layout(raw)
    except CsvFormatError as exc:
        result.errors.append(str(exc))
        return result
    result.columns = layout.describe()

    debits_negative = _debits_are_negative(layout)
    convention = _sign_convention(layout, account, debits_negative)
    seen_rows = Counter()
    categorizer = Categorizer(account.owner)
    for line_num, cells in layout.rows:
        row = _parse_row(layout, cells, convention, debits_negative)
        if isinstance(row, str):
            result.skip(f"line {line_num}: {row}")
            continue

        # The hash uses the amount as written (e.g. "-4.5", not "-4.50") so
        # files imported before amounts were normalized still dedupe.
        row_key = (row.date, row.description, row.amount)
        occurrence = seen_rows[row_key]
        seen_rows[row_key] += 1
        import_hash = _compute_import_hash(account.id, row.date, row.description, row.amount, occurrence)
        if Transaction.objects.filter(account=account, import_hash=import_hash).exists():
            result.duplicates += 1
            continue

        suggestion = categorizer.suggest(row.description, row.amount)
        Transaction.objects.create(
            account=account,
            date=row.date,
            time=row.time,
            description=row.description[:255],
            merchant=row.merchant[:255],
            amount=row.amount.quantize(_CENT),
            category=suggestion.category,
            category_source=suggestion.source,
            source=Transaction.Source.CSV_IMPORT,
            import_hash=import_hash,
        )
        result.created += 1
        if suggestion.category:
            result.categorized += 1

    if result.skipped > len(result.errors):
        result.errors.append(f"...and {result.skipped - len(result.errors)} more rows skipped")
    return result
