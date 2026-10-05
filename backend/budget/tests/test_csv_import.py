import io
from datetime import date, time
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
        text = "date,description,amount\n2026-09-01,WHOLE FOODS #123,-80\n2026-09-02,ZORBLAX LLC,-15\n"
        result = import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(result.categorized, 1)
        whole_foods = Transaction.objects.get(description="WHOLE FOODS #123")
        self.assertEqual((whole_foods.category, whole_foods.category_source), (groceries, "rule"))
        self.assertIsNone(Transaction.objects.get(description="ZORBLAX LLC").category)

    def test_known_merchants_are_categorized_without_any_rules(self):
        text = "date,description,amount\n2026-09-01,NETFLIX.COM,-15.99\n2026-09-02,ACME CORP PAYROLL,3200\n"
        result = import_transactions_csv(self.account, csv_file(text))
        self.assertEqual(result.categorized, 2)
        netflix = Transaction.objects.get(description="NETFLIX.COM")
        self.assertEqual((netflix.category.name, netflix.category_source), ("Subscriptions & Entertainment", "keyword"))
        self.assertEqual(Transaction.objects.get(description="ACME CORP PAYROLL").category.kind, "income")


class FlexibleFormatImportTests(TestCase):
    """Exports shaped the way real banks shape them, not the way we'd like."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("bob")
        self.account = Account.objects.create(owner=self.user, name="Checking")

    def imported(self, content, encoding="utf-8"):
        raw = content.encode(encoding) if isinstance(content, str) else content
        result = import_transactions_csv(self.account, io.BytesIO(raw))
        rows = {t.description: t for t in Transaction.objects.filter(account=self.account)}
        return result, rows

    def test_european_semicolon_export_with_foreign_headers(self):
        result, rows = self.imported(
            "Buchungstag;Verwendungszweck;Betrag\n13.09.2026;REWE Markt;-12,50\n01.09.2026;Gehalt;2.500,00\n"
        )
        self.assertEqual(result.errors, [])
        self.assertEqual((rows["REWE Markt"].date, rows["REWE Markt"].amount), (date(2026, 9, 13), Decimal("-12.50")))
        self.assertEqual(rows["Gehalt"].amount, Decimal("2500.00"))
        self.assertEqual(result.columns, {"date": "Buchungstag", "amount": "Betrag", "description": "Verwendungszweck"})

    def test_preamble_lines_and_transaction_date_preferred_over_post_date(self):
        result, rows = self.imported(
            "Account Statement\n"
            "Account:,12345678\n"
            "\n"
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
            "09/28/2026,09/29/2026,STARBUCKS #12,Food & Drink,Sale,-5.75,\n"
        )
        self.assertEqual((result.created, result.errors), (1, []))
        self.assertEqual(rows["STARBUCKS #12"].date, date(2026, 9, 28))
        self.assertEqual(result.columns["date"], "Transaction Date")

    def test_indian_bank_withdrawal_deposit_columns(self):
        result, rows = self.imported(
            "Txn Date,Value Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
            "01/09/26,01/09/26,UPI-SWIGGY,000123,450.00,,10550.00\n"
            "03/09/26,03/09/26,NEFT-SALARY,000124,,85000.00,95550.00\n"
        )
        self.assertEqual(result.errors, [])
        self.assertEqual((rows["UPI-SWIGGY"].date, rows["UPI-SWIGGY"].amount), (date(2026, 9, 1), Decimal("-450.00")))
        self.assertEqual(rows["NEFT-SALARY"].amount, Decimal("85000.00"))

    def test_unsigned_amounts_with_dr_cr_indicator(self):
        _, rows = self.imported("Date,Details,Amount,Type\n2026-09-01,Grocer,45.20,DR\n2026-09-02,Salary,3000,CR\n")
        self.assertEqual(rows["Grocer"].amount, Decimal("-45.20"))
        self.assertEqual(rows["Salary"].amount, Decimal("3000.00"))

    def test_card_statement_signs_flip_when_type_column_disagrees(self):
        # Capital One: charges positive, credits negative; only "Purchase" is
        # a known indicator, yet Interest/Payment rows must flip with it.
        _, rows = self.imported(
            "Transaction Date,Description,Type,Amount\n"
            "2026-02-02,WAL-MART,Purchase,2.50\n2026-02-03,PARCHMENT,Purchase,6.00\n"
            "2026-02-16,Payment received. Thank you!,Payment,-1000.00\n"
            "2026-03-02,INTEREST CHARGE ON PURCHASES,Interest,66.52\n"
            "2026-03-13,CREDIT-CASH BACK REWARD,Rewards Credit,-12.84\n"
        )
        self.assertEqual(rows["WAL-MART"].amount, Decimal("-2.50"))
        self.assertEqual(rows["Payment received. Thank you!"].amount, Decimal("1000.00"))
        self.assertEqual(rows["INTEREST CHARGE ON PURCHASES"].amount, Decimal("-66.52"))
        self.assertEqual(rows["CREDIT-CASH BACK REWARD"].amount, Decimal("12.84"))

    def test_signed_amounts_kept_when_type_column_agrees(self):
        _, rows = self.imported(
            "Date,Description,Type,Amount\n2026-09-01,Grocer,Sale,-45.20\n2026-09-02,Thanks,Payment,300\n"
        )
        self.assertEqual(rows["Grocer"].amount, Decimal("-45.20"))
        self.assertEqual(rows["Thanks"].amount, Decimal("300.00"))

    def test_credit_card_without_indicator_uses_statement_convention(self):
        text = "Date,Description,Amount\n2026-09-01,Grocer,45.20\n2026-09-02,Cafe,4.50\n2026-09-03,PAYMENT,-300\n"
        self.account.account_type = Account.AccountType.CREDIT_CARD
        self.account.save()
        _, rows = self.imported(text)
        self.assertEqual(rows["Grocer"].amount, Decimal("-45.20"))
        self.assertEqual(rows["PAYMENT"].amount, Decimal("300.00"))

    def test_checking_account_with_mostly_deposits_is_not_flipped(self):
        _, rows = self.imported("Date,Description,Amount\n2026-09-01,Pay,2000\n2026-09-15,Pay 2,2000\n2026-09-20,Rent,-900\n")
        self.assertEqual(rows["Pay"].amount, Decimal("2000.00"))
        self.assertEqual(rows["Rent"].amount, Decimal("-900.00"))

    def test_time_from_datetime_column_or_separate_time_column(self):
        _, rows = self.imported("Started Date,Description,Amount\n2026-09-01T14:32:05Z,Uber,-12.40\n")
        self.assertEqual((rows["Uber"].date, rows["Uber"].time), (date(2026, 9, 1), time(14, 32, 5)))

        _, rows = self.imported("Date,Time,Description,Amount\n09/02/2026,2:05 PM,Taxi,-9\n09/03/2026,,Bus,-2\n")
        self.assertEqual(rows["Taxi"].time, time(14, 5))
        self.assertIsNone(rows["Bus"].time)

    def test_headerless_debit_credit_and_balance_columns(self):
        result, rows = self.imported("2026-09-01,Coffee,4.50,,995.50\n2026-09-02,Paycheck,,2000.00,2995.50\n")
        self.assertEqual(result.errors, [])
        self.assertEqual(rows["Coffee"].amount, Decimal("-4.50"))
        self.assertEqual(rows["Paycheck"].amount, Decimal("2000.00"))

    def test_headerless_running_balance_is_not_mistaken_for_the_amount(self):
        _, rows = self.imported(
            "2026-09-01,Coffee,995.50,-4.50\n2026-09-02,Paycheck,2995.50,2000.00\n2026-09-03,Lunch,2983.50,-12.00\n"
        )
        self.assertEqual(rows["Coffee"].amount, Decimal("-4.50"))
        self.assertEqual(rows["Lunch"].amount, Decimal("-12.00"))

    def test_day_first_dates_inferred_from_the_column(self):
        _, rows = self.imported("date,description,amount\n03/04/2026,A,-1\n25/04/2026,B,-1\n")
        self.assertEqual(rows["A"].date, date(2026, 4, 3))

    def test_tab_delimited_cp1252_with_parenthesized_negatives(self):
        _, rows = self.imported("Date\tPayee\tAmount\n2026-09-01\tCafé Noir\t($4.50)\n", encoding="cp1252")
        self.assertEqual(rows["Café Noir"].amount, Decimal("-4.50"))

    def test_merchant_column_kept_alongside_description(self):
        _, rows = self.imported("Date,Description,Merchant,Amount\n2026-09-01,POS 4411 SQ *BLUE BOTTLE,Blue Bottle,-6\n")
        self.assertEqual(rows["POS 4411 SQ *BLUE BOTTLE"].merchant, "Blue Bottle")

    def test_month_names_and_repeated_page_headers(self):
        result, rows = self.imported(
            "Date,Description,Amount\nSep 1st 2026,Rent,-1500\nDate,Description,Amount\n02-Sep-2026,Gym,-40\n"
        )
        self.assertEqual((result.created, result.errors), (2, []))
        self.assertEqual(rows["Rent"].date, date(2026, 9, 1))

    def test_unreadable_files_report_a_single_reason(self):
        result, _ = self.imported(b"PK\x03\x04 not really a zip")
        self.assertEqual(result.created, 0)
        self.assertIn("Excel", result.errors[0])

        result, _ = self.imported("Date,Description\n2026-09-01,Coffee\n")
        self.assertEqual(result.errors, ["could not find an amount column"])

    def test_error_list_is_capped_but_skipped_counts_every_row(self):
        good = "".join(f"2026-09-{i + 1:02d},Row {i},-1\n" for i in range(10))
        bad = "".join(f"not a date,Bad {i},-1\n" for i in range(150))
        result, _ = self.imported("date,description,amount\n" + good + bad)
        self.assertEqual((result.created, result.skipped), (10, 150))
        self.assertEqual(len(result.errors), 101)
        self.assertEqual(result.errors[-1], "...and 50 more rows skipped")
