from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from accounts.models import Account
from assistant.finance_data import build_finance_context, load_transactions, parse_period, parse_question, recurring_charges
from assistant.views import SYSTEM_MESSAGE, fits_context
from budget.models import Category, Transaction

TODAY = date(2026, 9, 30)


class ParsePeriodTests(SimpleTestCase):
    def test_periods(self):
        cases = {
            "how much this month": (date(2026, 9, 1), date(2026, 9, 30)),
            "spending last month": (date(2026, 8, 1), date(2026, 8, 31)),
            "in the last 3 months": (date(2026, 7, 2), TODAY),
            "past two weeks": (date(2026, 9, 16), TODAY),
            "in august": (date(2026, 8, 1), date(2026, 8, 31)),
            "december 2025": (date(2025, 12, 1), date(2025, 12, 31)),
            "in december": (date(2025, 12, 1), date(2025, 12, 31)),  # most recent December
            "compare july and september": (date(2026, 7, 1), date(2026, 9, 30)),
            "this year": (date(2026, 1, 1), TODAY),
            "during 2025": (date(2025, 1, 1), date(2025, 12, 31)),
        }
        for text, (start, end) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_period(text, TODAY)[:2], (start, end))

    def test_may_the_verb_is_not_a_month(self):
        self.assertEqual(parse_period("may i afford a car", TODAY), (None, None, ""))
        self.assertEqual(parse_period("spending in may", TODAY)[0], date(2026, 5, 1))


class FinanceDataTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("erin")
        self.account = Account.objects.create(owner=self.user, name="Checking")
        dining = Category.objects.create(owner=self.user, name="Dining")
        fun = Category.objects.create(owner=self.user, name="Subscriptions & Entertainment")
        income = Category.objects.create(owner=self.user, name="Income", kind="income")
        rows = []
        for month in (7, 8, 9):
            rows += [
                (date(2026, month, 1), "ACME CORP PAYROLL", "3000", income),
                (date(2026, month, 5), "NETFLIX.COM", "-15.49", fun),
                (date(2026, month, 10), "CHIPOTLE 1234", "-14", dining),
                (date(2026, month, 20), "CHIPOTLE 1234", f"-{10 * month}", dining),
            ]
        rows.append((date(2026, 9, 12), "WAL-MART #4371 TEXARKANA TX", "-250", None))
        for day, description, amount, category in rows:
            Transaction.objects.create(
                account=self.account, date=day, description=description, amount=Decimal(amount), category=category
            )

    def context(self, question, previous=""):
        return build_finance_context(self.user, question, previous, today=TODAY)

    def test_overview_totals_are_precomputed(self):
        text = self.context("how am I doing?")
        self.assertIn("Data on file: 13 transactions from 2026-07-01 to 2026-09-20 in 3 month(s)", text)
        self.assertIn("2026-09 | 3,000.00 | 369.49 | 2,630.51 | 5", text)
        self.assertIn("Dining | 282.00 |", text)
        self.assertIn("Savings rate over the whole period:", text)

    def test_recurring_charges_need_a_steady_amount(self):
        names = [item["name"] for item in recurring_charges(load_transactions(self.user))]
        self.assertIn("NETFLIX.COM", names)
        # Chipotle visits vary (14 vs 70-90), so it isn't a subscription.
        self.assertNotIn("CHIPOTLE 1234", names)

    def test_category_period_and_direction_from_the_question(self):
        found = parse_question("how much did I spend on dining in august?", load_transactions(self.user), TODAY)
        self.assertEqual((found.categories, found.start, found.direction), (["Dining"], date(2026, 8, 1), "out"))
        text = self.context("how much did I spend on dining in august?")
        self.assertIn("2 transaction(s), total spent 94.00", text)

    def test_merchant_words_match_descriptions_even_misspelled(self):
        df = load_transactions(self.user)
        self.assertEqual(parse_question("what did I spend at walmart", df, TODAY).terms, ["walmart"])
        self.assertEqual(parse_question("chipolte total", df, TODAY).terms, ["chipotle"])
        self.assertIn("total spent 250.00", self.context("what did I spend at walmart"))

    def test_amount_threshold_and_largest(self):
        text = self.context("show transactions over $80")
        self.assertIn("(at least 80.00): 6 transaction(s)", text)

    def test_follow_up_keeps_the_previous_period(self):
        text = self.context("and on dining?", previous="what did I spend in july?")
        self.assertIn("(July 2026, category Dining", text)
        self.assertIn("total spent 84.00", text)

    @override_settings(ASSISTANT_FULL_DATA_ROWS=100)
    def test_small_histories_are_included_in_full(self):
        text = self.context("anything")
        self.assertIn("All 13 transactions:", text)
        self.assertIn("2026-07-05 | NETFLIX.COM | -15.49 | Subscriptions & Entertainment | Checking", text)

    @override_settings(ASSISTANT_FULL_DATA_ROWS=5)
    def test_large_histories_show_matching_rows_or_recent_ones(self):
        text = self.context("netflix charges")
        self.assertNotIn("All 13 transactions", text)
        self.assertIn("2026-08-05 | NETFLIX.COM", text)
        self.assertNotIn("| CHIPOTLE 1234 | -14.00", text)
        self.assertIn("Most recent 15 transactions:", self.context("how am I doing?"))

    def test_uncategorized_rows_get_a_marked_guess_and_transfers_are_not_spending(self):
        Transaction.objects.create(
            account=self.account, date=date(2026, 9, 14), description="SHELL OIL 5731", amount=Decimal("-40")
        )
        Transaction.objects.create(
            account=self.account, date=date(2026, 9, 15), description="PAYMENT THANK YOU", amount=Decimal("-500")
        )
        text = self.context("how much on transportation in september?")
        self.assertIn("2026-09-14 | SHELL OIL 5731 | -40.00 | Transportation* | Checking", text)
        self.assertIn("(September 2026, category Transportation): 1 transaction(s), total spent 40.00", text)
        # The card payment is reported apart, not as September spending.
        self.assertIn("1 transfers/card payments (out 500.00, in 0.00) are excluded", text)
        self.assertIn("2026-09 | 3,000.00 | 409.49 |", text)  # 369.49 + 40 Shell, not the 500 payment

    def test_another_users_data_never_appears(self):
        other = get_user_model().objects.create_user("frank")
        account = Account.objects.create(owner=other, name="Secret")
        Transaction.objects.create(account=account, date=TODAY, description="SECRET THING", amount=Decimal("-1"))
        self.assertNotIn("SECRET", self.context("anything"))


class FitsContextTests(SimpleTestCase):
    # The system message is part of every prompt, so it takes room too.
    @override_settings(OLLAMA_NUM_CTX=4096, ASSISTANT_MAX_REPLY_TOKENS=300)
    def test_prompt_plus_reply_must_fit_the_window(self):
        # (4096 - 300) tokens at about 3 characters each.
        room = 3796 * 3 - len(SYSTEM_MESSAGE)
        self.assertTrue(fits_context("x" * room))
        self.assertFalse(fits_context("x" * (room + 3)))

    @override_settings(OLLAMA_NUM_CTX=4096, ASSISTANT_MAX_REPLY_TOKENS=300, ASSISTANT_MAX_THINKING_TOKENS=384)
    def test_thinking_needs_room_too(self):
        # (4096 - 300 - 384) tokens at about 3 characters each.
        room = 3412 * 3 - len(SYSTEM_MESSAGE)
        self.assertTrue(fits_context("x" * room, thinking=True))
        self.assertFalse(fits_context("x" * (room + 3), thinking=True))
