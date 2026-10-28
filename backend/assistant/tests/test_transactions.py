from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from accounts.models import Account
from assistant.intent import ADD_TRANSACTION, UPDATE_TRANSACTION, classify_intent
from assistant.transactions import add_transaction, update_transaction
from budget.models import Category, RecurringTransaction, Transaction
from budget.services.recurring import advance, classify_cost, post_due

TODAY = date(2026, 10, 14)


class IntentRoutingTests(SimpleTestCase):
    def test_add_and_update_commands(self):
        self.assertEqual(classify_intent("add a $15.49 Netflix subscription monthly"), ADD_TRANSACTION)
        self.assertEqual(classify_intent("log $45 groceries at Walmart yesterday"), ADD_TRANSACTION)
        self.assertEqual(classify_intent("change my Netflix subscription to $17.99"), UPDATE_TRANSACTION)
        self.assertEqual(classify_intent("cancel my Netflix subscription"), UPDATE_TRANSACTION)

    def test_questions_and_other_commands_are_not_transactions(self):
        for message in ["How much did I spend this month?", "add AAPL to my watchlist 5 shares",
                        "add $500 to my savings goal", "what should I change about my budget?"]:
            self.assertNotIn(classify_intent(message), (ADD_TRANSACTION, UPDATE_TRANSACTION), message)


class CostClassificationTests(SimpleTestCase):
    def test_rent_and_subscriptions_are_fixed_and_repeat(self):
        self.assertEqual(classify_cost("Housing", "Rent", None, False), ("fixed", "monthly"))
        self.assertEqual(classify_cost("Subscriptions & Entertainment", "Netflix", None, False), ("fixed", "monthly"))

    def test_utilities_repeat_but_vary(self):
        self.assertEqual(classify_cost("Utilities", "Electric", None, False), ("variable", "monthly"))

    def test_groceries_are_one_off_variable(self):
        self.assertEqual(classify_cost("Groceries", "Walmart", None, False), ("variable", None))

    def test_user_wording_wins(self):
        self.assertEqual(classify_cost("Groceries", "Walmart", "weekly", False), ("variable", "weekly"))
        self.assertEqual(classify_cost("Housing", "Rent", None, True), ("fixed", None))

    def test_month_end_clamps_then_recovers(self):
        feb = advance(date(2026, 1, 31), "monthly", 31)
        self.assertEqual(feb, date(2026, 2, 28))
        self.assertEqual(advance(feb, "monthly", 31), date(2026, 3, 31))


class AddAndUpdateTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.account = Account.objects.create(owner=self.user, name="Checking")
        for name, kind in [("Subscriptions & Entertainment", "expense"), ("Groceries", "expense"),
                           ("Dining", "expense"), ("Housing", "expense")]:
            Category.objects.create(owner=self.user, name=name, kind=kind)

    def test_subscription_becomes_recurring_fixed_cost(self):
        outcome = add_transaction(self.user, "add a $15.49 Netflix subscription", TODAY)
        recurring = RecurringTransaction.objects.get()
        self.assertEqual((recurring.amount, recurring.frequency, recurring.cost_type), (Decimal("-15.49"), "monthly", "fixed"))
        self.assertEqual(recurring.next_date, date(2026, 11, 14))
        transaction = Transaction.objects.get()
        self.assertEqual((transaction.date, transaction.recurring_id, transaction.cost_type), (TODAY, recurring.id, "fixed"))
        self.assertIn("recurring", outcome.reply)

    def test_groceries_are_a_one_time_variable_cost(self):
        add_transaction(self.user, "log $45.50 groceries at Walmart yesterday", TODAY)
        transaction = Transaction.objects.get()
        self.assertEqual((transaction.amount, transaction.date, transaction.cost_type), (Decimal("-45.50"), date(2026, 10, 13), "variable"))
        self.assertFalse(RecurringTransaction.objects.exists())

    def test_explicit_frequency_and_past_start_backfills(self):
        add_transaction(self.user, "add $20 gym membership weekly on 2026-09-30", TODAY)
        self.assertEqual(Transaction.objects.count(), 3)  # Sep 30, Oct 7, Oct 14

    def test_income_is_positive(self):
        add_transaction(self.user, "record $2,500 salary income one time", TODAY)
        self.assertEqual(Transaction.objects.get().amount, Decimal("2500"))

    def test_missing_amount_saves_nothing(self):
        outcome = add_transaction(self.user, "add a netflix subscription", TODAY)
        self.assertFalse(outcome.changed)
        self.assertFalse(Transaction.objects.exists())

    def test_update_recurring_amount_applies_to_future_only(self):
        add_transaction(self.user, "add a $15.49 Netflix subscription", TODAY)
        update_transaction(self.user, "change my Netflix subscription to $17.99", TODAY)
        self.assertEqual(RecurringTransaction.objects.get().amount, Decimal("-17.99"))
        self.assertEqual(Transaction.objects.get().amount, Decimal("-15.49"))
        post_due(RecurringTransaction.objects.get(), date(2026, 11, 14))
        self.assertEqual(list(Transaction.objects.order_by("date").values_list("amount", flat=True)), [Decimal("-15.49"), Decimal("-17.99")])

    def test_cancel_stops_posting(self):
        add_transaction(self.user, "add a $15.49 Netflix subscription", TODAY)
        update_transaction(self.user, "cancel my Netflix subscription", TODAY)
        self.assertEqual(post_due(RecurringTransaction.objects.get(), date(2027, 1, 1)), 0)

    def test_update_one_time_transaction_category(self):
        add_transaction(self.user, "log $30 Mario's Pizza one time", TODAY)
        outcome = update_transaction(self.user, "change the Mario's Pizza transaction category to Dining", TODAY)
        self.assertEqual(Transaction.objects.get().category.name, "Dining", outcome.reply)

    def test_update_unknown_target(self):
        outcome = update_transaction(self.user, "change my Hulu subscription to $9", TODAY)
        self.assertFalse(outcome.changed)


class MisfireGuardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("dave")

    def test_questions_are_not_commands(self):
        for message in ["Can you rent in personal finance?", "how do I add a $15 subscription?"]:
            self.assertEqual(classify_intent(message), "general", message)

    def test_multi_item_sentence_saves_nothing(self):
        message = "add Google Workspace 20 Electricity 100 Insurance 140 Grocery 200 these all expenses"
        outcome = add_transaction(self.user, message, TODAY)
        self.assertFalse(outcome.changed)
        self.assertFalse(Transaction.objects.exists())
