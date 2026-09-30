import csv
import hashlib
import io
from dataclasses import dataclass, field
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


def _compute_import_hash(account_id, transaction_date, description, amount) -> str:
    raw = f"{account_id}|{transaction_date}|{description}|{amount}"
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

    for line_num, raw_row in enumerate(reader, start=2):
        row = {(key or "").strip().lower(): (value or "").strip() for key, value in raw_row.items()}
        raw_date = row.get("date")
        description = row.get("description") or row.get("memo") or ""
        transaction_date = parse_date(raw_date) if raw_date else None

        if not transaction_date or not description:
            result.errors.append(f"line {line_num}: missing date or description")
            continue

        try:
            amount = _parse_amount(row)
        except InvalidOperation:
            result.errors.append(f"line {line_num}: invalid amount")
            continue

        import_hash = _compute_import_hash(account.id, transaction_date, description, amount)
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
