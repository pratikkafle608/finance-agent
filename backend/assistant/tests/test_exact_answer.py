import json
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import Account
from assistant.exact_answer import SOURCE_NOTE, exact_answer
from budget.models import Category, Transaction

TODAY = date(2026, 9, 30)


class ExactAnswerTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("erin")
        self.account = Account.objects.create(owner=self.user, name="Checking", current_balance=Decimal("1200.5"))
        self.card = Account.objects.create(
            owner=self.user, name="Visa", account_type=Account.AccountType.CREDIT_CARD, current_balance=Decimal("80")
        )
        names = ["Dining", "Groceries", "Transportation", "Transfers", "Income"]
        categories = {name: Category.objects.create(owner=self.user, name=name) for name in names}
        for day, description, amount, category in [
            (date(2026, 8, 10), "CHIPOTLE 1234", "-14", "Dining"),
            (date(2026, 9, 1), "ACME CORP PAYROLL", "3000", "Income"),
            (date(2026, 9, 10), "CHIPOTLE 1234", "-20.25", "Dining"),
            (date(2026, 9, 12), "OLIVE GARDEN", "-30", "Dining"),
            (date(2026, 9, 13), "KROGER", "-200", "Groceries"),
            (date(2026, 9, 14), "SHELL OIL", "-40", "Transportation"),
            (date(2026, 9, 15), "CARD PAYMENT", "-500", "Transfers"),
            (date(2026, 9, 16), "ZORBLAX LLC", "-900", None),
        ]:
            Transaction.objects.create(
                account=self.account, date=day, description=description, amount=Decimal(amount),
                category=categories.get(category),
            )

    def ask(self, question, previous=""):
        answer = exact_answer(self.user, question, previous, today=TODAY)
        return answer and answer.removesuffix(SOURCE_NOTE)

    def test_spending_questions(self):
        cases = {
            "How much did I spend on dining in September 2026?": "**$50.25** on Dining in September 2026, over 2 transactions",
            "how much have I spent on groceries this month": "**$200.00** on Groceries in September 2026, over 1 transaction.",
            "How much did I spend last month?": "**$14.00** in August 2026",
            "How much did I spend on dining?": "**$64.25** on Dining across all your records (2026-08-10 to 2026-09-16)",
            "how much did i spend at chipotle in september": '**$20.25** on transactions mentioning "chipotle"',
            "How much did I spend on dining and groceries this month?": "**$250.25** on ",
            "What was my total spending in September?": "**$1,190.25** in September 2026",
            "How much did I spend on dining in 2026?": "**$64.25** on Dining in 2026",
            "how much did I spend in the last 2 months": "in the last 2 month(s)",
            "How much did I spend on dining in July 2026?": "I found no spending on Dining in July 2026.",
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertIn(expected, self.ask(question) or "")

    def test_transfers_are_left_out_and_said_so(self):
        self.assertIn("Transfers and card payments aren't counted.", self.ask("How much did I spend this month?"))

    def test_biggest_category_names_a_real_category(self):
        for question in ["What is my biggest spending category?", "what do I spend the most on?", "Where does most of my money go?"]:
            with self.subTest(question=question):
                answer = self.ask(question)
                self.assertIn("is **Groceries**: $200.00", answer)
                self.assertIn("Next: Dining ($64.25), Transportation ($40.00).", answer)
                self.assertIn("$900.00 has no category yet", answer)
        self.assertIn("in August 2026 is **Dining**: $14.00", self.ask("What was my biggest spending category last month?"))

    def test_largest_single_expense_is_not_a_category_or_transfer(self):
        self.assertEqual(
            self.ask("What was my largest single expense in September?"),
            "Your largest single expense in September 2026 was **$900.00** at ZORBLAX LLC on 2026-09-16.",
        )
        self.assertIn("**$14.00** at CHIPOTLE 1234 on 2026-08-10", self.ask("What was my biggest purchase last month?"))

    def test_which_month_cost_more(self):
        for question in [
            "Did I spend more in August or September 2026?", "Did I spend more in September or August?",
            "Did I spend more this month or last month?",
        ]:  # fmt: skip
            with self.subTest(question=question):
                self.assertEqual(
                    self.ask(question),
                    "You spent more in **September 2026**: $1,190.25, against $14.00 in August 2026 ($1,176.25 more).",
                )

    def test_balances(self):
        for question in ["What is my account balance?", "what's my balance", "How much money do I have?"]:
            with self.subTest(question=question):
                self.assertEqual(self.ask(question), "Your account balances:\n- Checking: 1,200.50 USD\n- Visa: 80.00 USD owed")

    def test_a_follow_up_keeps_the_period_and_states_it(self):
        self.assertIn("on Dining in August 2026", self.ask("How much did I spend on dining?", "What did I buy in August?"))

    def test_anything_not_fully_understood_is_left_to_the_model(self):
        for question in [
            "How can I reduce my spending?", "Why did I spend so much on dining?", "Should I spend less on dining?",
            "How much did I spend on gas?",  # only part of Transportation
            "How much did I spend on vet bills?", "How much more did I spend on dining this month?",
            "How much did I spend on dining compared to groceries?", "How much did I spend on dining per month?",
            "How much did I spend in July and September?", "How much did I spend since August?", "How much did I spend until September 2026?",
            "How much did I spend on dining before September?", "How much did I spend on September 10?",
            "How much did I spend on purchases over $50?", "How much did I spend this quarter?",
            "How much did I not spend on dining?", "How much did I spend on that?", "How much did I spend a week?",
            "How much did I spend on my credit card?", "How much did I spend on everything except dining?",
            "What is my biggest dining expense?", "What are my biggest expenses?", "Did I spend more on dining or groceries?",
            "Did I spend more in July, August or September?", "What is my second biggest spending category?",
            "What will my balance be next month?", "Is my balance enough for a car?", "What is inflation?", "",
        ]:  # fmt: skip
            with self.subTest(question=question):
                self.assertIsNone(self.ask(question))

    def test_other_users_and_empty_histories(self):
        other = get_user_model().objects.create_user("sam")
        self.assertIsNone(exact_answer(other, "How much did I spend on dining?", today=TODAY))
        self.assertIsNone(exact_answer(other, "What is my balance?", today=TODAY))

    async def test_chat_replies_without_calling_the_model(self):
        await self.async_client.aforce_login(self.user)
        with mock.patch("assistant.views.httpx.AsyncClient", side_effect=AssertionError("model was called")):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": "How much did I spend on dining in September 2026?"}),
                content_type="application/json",
            )
            body = b"".join([chunk async for chunk in response.streaming_content]).decode()
        self.assertIn("$50.25", body)
        self.assertTrue(body.endswith("event: done\ndata: {}\n\n"))
