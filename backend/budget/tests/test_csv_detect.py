from datetime import date, time
from decimal import Decimal

from django.test import SimpleTestCase

from budget.services.csv_detect import header_roles, parse_amount, parse_date, rank_date_formats, split_datetime


class ParseAmountTests(SimpleTestCase):
    def test_formats(self):
        cases = {
            "-4.50": Decimal("-4.50"),
            "$1,234.56": Decimal("1234.56"),
            "(4.50)": Decimal("-4.50"),
            "4.50-": Decimal("-4.50"),
            "-€4,50": Decimal("-4.50"),
            "12.00 DR": Decimal("-12.00"),
            "12.00 CR": Decimal("12.00"),
            "1.234,56": Decimal("1234.56"),
            "1 234.56 USD": Decimal("1234.56"),
            "+20": Decimal("20"),
            "1,500": Decimal("1500"),
            "\u22121500": Decimal("-1500"),
            "-1,50,000": Decimal("-150000"),
            "1500 dollars": Decimal("1500"),
            "US$20": Decimal("20"),
            "1\u202f234,50 \u20ac": Decimal("1234.50"),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_amount(raw), expected)

    def test_column_level_decimal_comma(self):
        self.assertEqual(parse_amount("1.500", decimal_comma=True), Decimal("1500"))

    def test_non_numbers(self):
        for raw in ["", "abc", "2026-09-01", "12/03/2026", "Main St Dr"]:
            with self.subTest(raw=raw):
                self.assertIsNone(parse_amount(raw))


class ParseDateTimeTests(SimpleTestCase):
    def test_date_formats(self):
        cases = {
            "2026-09-01": date(2026, 9, 1),
            "20260901": date(2026, 9, 1),
            "09/01/2026": date(2026, 9, 1),
            "1.9.2026": date(2026, 9, 1),
            "01 Sep 2026": date(2026, 9, 1),
            "Sept 1, 2026": date(2026, 9, 1),
            "Tue, 01 Sep 2026": date(2026, 9, 1),
            "2026-09-01 14:32:05": date(2026, 9, 1),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_date(raw), expected)

    def test_not_dates(self):
        for raw in ["2026-13-01", "Coffee 12/3", "12345", "-4.50"]:
            with self.subTest(raw=raw):
                self.assertIsNone(parse_date(raw))

    def test_split_datetime(self):
        self.assertEqual(split_datetime("2026-09-01T14:32:05+02:00"), ("2026-09-01", time(14, 32, 5)))
        self.assertEqual(split_datetime("09/01/2026 2:05 pm"), ("09/01/2026", time(14, 5)))
        self.assertEqual(split_datetime("09/01/2026"), ("09/01/2026", None))

    def test_one_unambiguous_value_makes_the_column_day_first(self):
        self.assertEqual(parse_date("03/04/2026", rank_date_formats(["03/04/2026", "25/04/2026"])), date(2026, 4, 3))
        self.assertEqual(parse_date("03/04/2026", rank_date_formats(["03/04/2026"])), date(2026, 3, 4))

    def test_all_ambiguous_dates_resolved_by_what_looks_like_a_statement(self):
        # US order would read these as Jan 9 and Mar 9: two months apart.
        formats = rank_date_formats(["01/09/26", "03/09/26", "07/09/26"])
        self.assertEqual(parse_date("03/09/26", formats), date(2026, 9, 3))


class HeaderRoleTests(SimpleTestCase):
    def test_roles(self):
        self.assertEqual(header_roles("Transaction Date"), {"date": 3})
        self.assertEqual(header_roles("Post Date"), {"date": 2})
        self.assertEqual(header_roles("Running Balance"), {"balance": 3})
        self.assertEqual(header_roles("Money Out"), {"debit": 3})
        self.assertEqual(header_roles("Paid in"), {"credit": 3})
        self.assertEqual(header_roles("Debit/Credit"), {"indicator": 2, "amount": 1})
        self.assertEqual(header_roles("Amount (USD)"), {"amount": 3})
        self.assertEqual(header_roles("Payee"), {"description": 2, "merchant": 3})
        self.assertEqual(header_roles("Category"), {})
        self.assertEqual(header_roles("Cost"), {"cost": 3})
        self.assertEqual(header_roles("TotalCost"), {"cost": 4})
        self.assertEqual(header_roles("Overhead"), {"cost": 2, "description": 2})
        self.assertEqual(header_roles("Income"), {"credit": 3})
        self.assertEqual(header_roles("Transaction ID"), {"other": 1})
