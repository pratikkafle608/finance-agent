import csv
import hashlib
import io
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.utils.dateparse import parse_date

from ..models import Transaction
from .categorization import categorize


@dataclass
class ImportResult:
    created: int = 0
    duplicates: int = 0
    categorized: int = 0
    errors: list = field(default_factory=list)


def _clean_decimal(raw: str) -> Decimal:
    return Decimal((raw or "0").replace(",", "").replace("$", "").strip() or "0")


def _parse_amount(row: dict) -> Decimal:
    if row.get("amount"):
        return _clean_decimal(row["amount"])
    return _clean_decimal(row.get("credit", "")) - _clean_decimal(row.get("debit", ""))


_DATE_FORMATS = ["%m/%d/%Y", "%m/%d/%y"]


def _parse_date(raw: str):
    """ISO dates first, then the US formats most bank exports use.
    Returns None for anything unparseable or impossible (e.g. month 13).
    """
    try:
        parsed = parse_date(raw)
    except ValueError:
        return None
    if parsed:
        return parsed
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _compute_import_hash(account_id, transaction_date, description, amount, occurrence=0) -> str:
    """Identifies a CSV row across re-imports. `occurrence` counts identical
    rows earlier in the same file (two same-day coffees are two real
    purchases); it's omitted for the first so earlier imports' hashes match.
    """
    raw = f"{account_id}|{transaction_date}|{description}|{amount}"
    if occurrence:
        raw += f"|{occurrence}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def import_transactions_csv(account, file_obj) -> ImportResult:
    """Parses a bank-exported CSV (date, description, amount OR debit/credit
    columns) into Transaction rows, deduping re-imports and applying the
    owner's CategorizationRule set to each new row.
    """
    result = ImportResult()
    text_stream = io.TextIOWrapper(file_obj, encoding="utf-8-sig")
    reader = csv.DictReader(text_stream)
    reader.fieldnames = [(name or "").strip().lower() for name in (reader.fieldnames or [])]
    seen_rows = Counter()

    for line_num, raw_row in enumerate(reader, start=2):
        row = {(key or "").strip().lower(): (value or "").strip() for key, value in raw_row.items()}
        raw_date = row.get("date")
        description = row.get("description") or row.get("memo") or ""
        transaction_date = _parse_date(raw_date) if raw_date else None

        if not transaction_date or not description:
            result.errors.append(f"line {line_num}: missing or invalid date or description")
            continue

        try:
            amount = _parse_amount(row)
        except InvalidOperation:
            result.errors.append(f"line {line_num}: invalid amount")
            continue

        row_key = (transaction_date, description, amount)
        occurrence = seen_rows[row_key]
        seen_rows[row_key] += 1
        import_hash = _compute_import_hash(account.id, transaction_date, description, amount, occurrence)
        if Transaction.objects.filter(account=account, import_hash=import_hash).exists():
            result.duplicates += 1
            continue

        category = categorize(description, owner=account.owner)

        Transaction.objects.create(
            account=account,
            date=transaction_date,
            description=description,
            merchant=row.get("merchant", ""),
            amount=amount,
            category=category,
            source=Transaction.Source.CSV_IMPORT,
            import_hash=import_hash,
        )
        result.created += 1
        if category:
            result.categorized += 1

    return result
