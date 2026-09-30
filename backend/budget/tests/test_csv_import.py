import io
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import Account
from budget.models import CategorizationRule, Category, Transaction
from budget.services.csv_import import import_transactions_csv


def csv_file(text: str) -> io.BytesIO:
    return io.BytesIO(text.encode("utf-8"))


class CsvImportTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.account = Account.objects.create(owner=self.user, name="Checking")

    def test_imports_signed_amount_column(self):
        result = import_transactions_csv(
            self.account, csv_file("Date,Description,Amount\n2026-09-01,Coffee,-4.50\n2026-09-02,Paycheck,2000\n")
        )
        self.assertEqual((result.created, result.duplicates, result.errors), (2, 0, []))
        amounts = sorted(Transaction.objects.values_list("amount", flat=True))
        self.assertEqual(amounts, [Decimal("-4.50"), Decimal("2000.00")])
        self.assertTrue(all(t.source == Transaction.Source.CSV_IMPORT for t in Transaction.objects.all()))

    def test_imports_debit_credit_columns_and_currency_formatting(self):
        text = 'Date,Description,Debit,Credit\n2026-09-01,Rent,"$1,500.00",\n2026-09-02,Refund,,$25\n'
        import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(Transaction.objects.get(description="Rent").amount, Decimal("-1500.00"))
        self.assertEqual(Transaction.objects.get(description="Refund").amount, Decimal("25.00"))

    def test_header_case_whitespace_and_bom_are_ignored(self):
        text = "﻿ Date , DESCRIPTION ,Amount\n2026-09-01,Coffee,-3\n"
        self.assertEqual(import_transactions_csv(self.account, csv_file(text)).created, 1)

    def test_memo_column_is_used_as_description(self):
        import_transactions_csv(self.account, csv_file("date,memo,amount\n2026-09-01,Bus fare,-2.75\n"))
        self.assertTrue(Transaction.objects.filter(description="Bus fare").exists())

    def test_us_date_formats(self):
        text = "date,description,amount\n09/03/2026,Lunch,-12\n09/04/26,Dinner,-30\n"
        import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(Transaction.objects.get(description="Lunch").date, date(2026, 9, 3))
        self.assertEqual(Transaction.objects.get(description="Dinner").date, date(2026, 9, 4))

    def test_bad_rows_are_reported_by_line_without_aborting(self):
        text = (
            "date,description,amount\n"
            "2026-09-01,Good,-1\n"
            "2026-13-01,Impossible date,-1\n"
            ",No date,-1\n"
            "2026-09-01,,-1\n"
            "2026-09-01,Bad amount,abc\n"
        )
        result = import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(result.created, 1)
        self.assertEqual(
            result.errors,
            [
                "line 3: missing or invalid date or description",
                "line 4: missing or invalid date or description",
                "line 5: missing or invalid date or description",
                "line 6: invalid amount",
            ],
        )

    def test_reimport_is_deduplicated(self):
        text = "date,description,amount\n2026-09-01,Coffee,-4.50\n2026-09-02,Lunch,-12\n"
        import_transactions_csv(self.account, csv_file(text))
        result = import_transactions_csv(self.account, csv_file(text))
        self.assertEqual((result.created, result.duplicates), (0, 2))
        self.assertEqual(Transaction.objects.count(), 2)

    def test_identical_rows_in_one_file_are_separate_transactions(self):
        text = "date,description,amount\n2026-09-02,Coffee,-4.50\n2026-09-02,Coffee,-4.50\n"
        self.assertEqual(import_transactions_csv(self.account, csv_file(text)).created, 2)
        # ...and re-importing the same file still adds nothing.
        self.assertEqual(import_transactions_csv(self.account, csv_file(text)).duplicates, 2)
        self.assertEqual(Transaction.objects.count(), 2)

    def test_overlapping_export_only_adds_new_rows(self):
        import_transactions_csv(self.account, csv_file("date,description,amount\n2026-09-01,Coffee,-4.50\n"))
        result = import_transactions_csv(
            self.account, csv_file("date,description,amount\n2026-09-01,Coffee,-4.50\n2026-09-05,Gym,-40\n")
        )
        self.assertEqual((result.created, result.duplicates), (1, 1))

    def test_same_row_in_another_account_is_not_a_duplicate(self):
        other = Account.objects.create(owner=self.user, name="Savings")
        text = "date,description,amount\n2026-09-01,Transfer,100\n"
        import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(import_transactions_csv(other, csv_file(text)).created, 1)

    def test_rules_categorize_new_rows(self):
        groceries = Category.objects.create(owner=self.user, name="Groceries")
        CategorizationRule.objects.create(owner=self.user, category=groceries, pattern="whole foods")
        text = "date,description,amount\n2026-09-01,WHOLE FOODS #123,-80\n2026-09-02,Cinema,-15\n"
        result = import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(result.categorized, 1)
        self.assertEqual(Transaction.objects.get(description="WHOLE FOODS #123").category, groceries)
        self.assertIsNone(Transaction.objects.get(description="Cinema").category)
