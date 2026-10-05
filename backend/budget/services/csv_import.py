import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from accounts.models import Account

from ..models import Transaction
from .categorization import Categorizer
from .csv_detect import CsvFormatError, Layout, detect_layout, indicator_sign, parse_date, parse_time

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_REPORTED_ERRORS = 100
_CENT = Decimal("0.01")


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


def _raw_amount(layout: Layout, cells: list[str]) -> Decimal | None:
    """The amount as the file writes it, before any sign convention."""
    if "amount" in layout.columns:
        return layout.amount(cells, "amount")
    debit, credit = layout.amount(cells, "debit"), layout.amount(cells, "credit")
    if debit is None and credit is None:
        return None
    # Some banks write debits as negatives already, some as positives.
    return abs(credit or Decimal("0")) - abs(debit or Decimal("0"))


def _sign_convention(layout: Layout, account) -> int | None:
    """How to read the file's signs: 1 keeps them, -1 flips them (card
    statements write charges as positive), None means amounts are unsigned
    and each row's indicator decides.

    A Type column only covers the values we know ("Purchase", not
    "Interest"), so rather than trusting it row by row it's used to learn
    which way the whole file leans.
    """
    amounts = [
        (amount, indicator_sign(layout.cell(cells, "indicator")))
        for _, cells in layout.rows
        if (amount := _raw_amount(layout, cells))
    ]
    if not any(amount < 0 for amount, _ in amounts) or not any(amount > 0 for amount, _ in amounts):
        return None if "indicator" in layout.columns else 1
    if "indicator" in layout.columns:
        agree = sum(1 for amount, sign in amounts if amount * sign > 0)
        disagree = sum(1 for amount, sign in amounts if amount * sign < 0)
        return -1 if disagree > agree else 1
    if "amount" in layout.columns and account.account_type == Account.AccountType.CREDIT_CARD:
        positive = sum(1 for amount, _ in amounts if amount > 0)
        return -1 if positive > len(amounts) / 2 else 1
    return 1


def _row_amount(layout: Layout, cells: list[str], convention: int | None) -> Decimal | None:
    amount = _raw_amount(layout, cells)
    if amount is None:
        return None
    if convention is not None:
        return amount * convention
    sign = indicator_sign(layout.cell(cells, "indicator"))
    return abs(amount) * sign if sign else amount


def _parse_row(layout: Layout, cells: list[str], convention: int | None) -> ParsedRow | str:
    """The row as a transaction, or the reason it can't be one."""
    raw_date = layout.cell(cells, "date")
    description = layout.cell(cells, "description") or next(
        (cells[index] for index in layout.description_fallbacks if cells[index]), ""
    )
    transaction_date = parse_date(raw_date, layout.date_formats) if raw_date else None
    if not transaction_date or not description:
        return "missing or invalid date or description"

    amount = _row_amount(layout, cells, convention)
    if amount is None:
        return "invalid amount"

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

    convention = _sign_convention(layout, account)
    seen_rows = Counter()
    categorizer = Categorizer(account.owner)
    for line_num, cells in layout.rows:
        row = _parse_row(layout, cells, convention)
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
