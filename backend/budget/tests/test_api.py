from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from accounts.models import Account
from budget.models import Category, Transaction


class BudgetApiTests(APITestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice")
        self.bob = get_user_model().objects.create_user("bob")
        self.account = Account.objects.create(owner=self.alice, name="Checking")
        self.bob_account = Account.objects.create(owner=self.bob, name="Bob's")
        self.bob_category = Category.objects.create(owner=self.bob, name="Bob's category")
        self.client.force_authenticate(self.alice)

    def test_requires_authentication(self):
        self.client.force_authenticate(None)
        for url in ["/api/budget/transactions/", "/api/budget/categories/", "/api/budget/budgets/"]:
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_transactions_are_scoped_to_owner(self):
        Transaction.objects.create(account=self.account, date=date(2026, 9, 1), description="Mine", amount=-1)
        Transaction.objects.create(account=self.bob_account, date=date(2026, 9, 1), description="Bob's", amount=-1)
        response = self.client.get("/api/budget/transactions/")
        self.assertEqual([t["description"] for t in response.json()], ["Mine"])

    def test_transaction_filters(self):
        for day, description in [(1, "Early"), (15, "Middle"), (28, "Late")]:
            Transaction.objects.create(account=self.account, date=date(2026, 9, day), description=description, amount=-1)
        response = self.client.get("/api/budget/transactions/", {"date_from": "2026-09-10", "date_to": "2026-09-20"})
        self.assertEqual([t["description"] for t in response.json()], ["Middle"])

    def test_cannot_create_transaction_in_another_users_account(self):
        response = self.client.post(
            "/api/budget/transactions/",
            {"account": self.bob_account.id, "date": "2026-09-01", "description": "x", "amount": "-1"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("account", response.json())

    def test_cannot_use_another_users_category(self):
        response = self.client.post(
            "/api/budget/transactions/",
            {
                "account": self.account.id,
                "date": "2026-09-01",
                "description": "x",
                "amount": "-1",
                "category": self.bob_category.id,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("category", response.json())
        budget = self.client.post(
            "/api/budget/budgets/", {"category": self.bob_category.id, "month": "2026-09-01", "amount": "100"}
        )
        self.assertEqual(budget.status_code, 400)
        rule = self.client.post("/api/budget/rules/", {"category": self.bob_category.id, "pattern": "x"})
        self.assertEqual(rule.status_code, 400)

    def upload(self, account_id, content=b"date,description,amount\n2026-09-01,Coffee,-4.50\n"):
        data = {"file": SimpleUploadedFile("t.csv", content, content_type="text/csv")}
        if account_id is not None:
            data["account"] = account_id
        return self.client.post("/api/budget/transactions/import_csv/", data, format="multipart")

    def test_import_csv_endpoint(self):
        response = self.upload(self.account.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "created": 1,
                "duplicates": 0,
                "categorized": 1,  # "Coffee" is in the built-in catalog
                "skipped": 0,
                "errors": [],
                "columns": {"date": "date", "description": "description", "amount": "amount"},
            },
        )

    def test_import_csv_requires_account_and_file(self):
        self.assertEqual(self.upload(None).status_code, 400)
        response = self.client.post("/api/budget/transactions/import_csv/", {"account": self.account.id})
        self.assertEqual(response.status_code, 400)

    def test_import_csv_rejects_another_users_account(self):
        self.assertEqual(self.upload(self.bob_account.id).status_code, 404)
        self.assertFalse(Transaction.objects.exists())


class AddTransactionApiTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("carol")
        self.account = Account.objects.create(owner=self.user, name="Checking")
        Category.objects.create(owner=self.user, name="Subscriptions & Entertainment")
        self.client.force_authenticate(self.user)

    def post(self, **extra):
        body = {"account": self.account.id, "date": "2026-10-01", "description": "Netflix", "amount": "-15.49", **extra}
        return self.client.post("/api/budget/transactions/", body, format="json")

    def test_plain_create_is_one_time_and_gets_a_cost_type(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["cost_type"], "fixed")
        self.assertFalse(Transaction.objects.get().recurring_id)

    def test_frequency_creates_a_recurring_series(self):
        response = self.post(frequency="weekly", date="2026-10-01")
        self.assertEqual(response.status_code, 201)
        self.assertGreater(Transaction.objects.filter(recurring__isnull=False).count(), 1)

    def test_auto_frequency_repeats_a_subscription(self):
        self.post(frequency="")
        from budget.models import RecurringTransaction
        self.assertEqual(RecurringTransaction.objects.get().frequency, "monthly")

    def test_rejects_unknown_frequency(self):
        self.assertEqual(self.post(frequency="hourly").status_code, 400)
