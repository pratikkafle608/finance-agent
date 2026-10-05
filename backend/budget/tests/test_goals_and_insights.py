from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APITestCase

from accounts.models import Account
from budget.models import Budget, Category, Goal, Transaction
from budget.services import insights
from budget.services.insights import monthly_insights


class GoalApiTests(APITestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice")
        self.bob = get_user_model().objects.create_user("bob")
        self.client.force_authenticate(self.alice)

    def test_create_and_list_with_progress(self):
        response = self.client.post(
            "/api/budget/goals/",
            {"name": "Emergency fund", "target_amount": "6000", "saved_amount": "1500", "target_date": "2027-06-01"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(response.json()["progress_percent"], 25.0)
        self.assertEqual(Goal.objects.get().owner, self.alice)

    def test_progress_caps_at_100(self):
        Goal.objects.create(owner=self.alice, name="Done", target_amount=100, saved_amount=250)
        self.assertEqual(self.client.get("/api/budget/goals/").json()[0]["progress_percent"], 100.0)

    def test_scoped_to_owner(self):
        goal = Goal.objects.create(owner=self.bob, name="Bob's", target_amount=100)
        self.assertEqual(self.client.get("/api/budget/goals/").json(), [])
        self.assertEqual(self.client.get(f"/api/budget/goals/{goal.id}/").status_code, 404)

    def test_validation(self):
        bad = self.client.post("/api/budget/goals/", {"name": "Zero", "target_amount": "0"}, format="json")
        self.assertEqual(bad.status_code, 400)
        Goal.objects.create(owner=self.alice, name="Trip", target_amount=100)
        duplicate = self.client.post("/api/budget/goals/", {"name": "Trip", "target_amount": "50"}, format="json")
        self.assertEqual(duplicate.status_code, 400)
        # Another user may reuse the name.
        Goal.objects.create(owner=self.bob, name="Car", target_amount=100)
        ok = self.client.post("/api/budget/goals/", {"name": "Car", "target_amount": "50"}, format="json")
        self.assertEqual(ok.status_code, 201)


FIXED_TODAY = date(2026, 9, 15)


class FakeDate(date):
    @classmethod
    def today(cls):
        return FIXED_TODAY


@mock.patch.object(insights, "date", FakeDate)
class MonthlyInsightsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        account = Account.objects.create(owner=self.user, name="Checking")
        self.dining = Category.objects.create(owner=self.user, name="Dining")
        rent = Category.objects.create(owner=self.user, name="Rent")
        Budget.objects.create(owner=self.user, category=self.dining, month=date(2026, 9, 1), amount=Decimal("100"))

        def tx(day, description, amount, category=None):
            Transaction.objects.create(
                account=account, date=day, description=description, amount=Decimal(amount), category=category
            )

        tx(date(2026, 9, 1), "Paycheck", "3000")
        tx(date(2026, 9, 1), "Rent", "-1200", rent)
        tx(date(2026, 9, 3), "Sushi", "-60", self.dining)
        tx(date(2026, 9, 3), "Sushi", "-60", self.dining)
        tx(date(2026, 9, 10), "Mystery", "-5")
        tx(date(2026, 8, 20), "Old dinner", "-40", self.dining)
        tx(date(2026, 3, 1), "Too old for trend", "-999")
        other = get_user_model().objects.create_user("bob")
        tx_other = Account.objects.create(owner=other, name="Bob")
        Transaction.objects.create(account=tx_other, date=date(2026, 9, 2), description="Bob", amount=Decimal("-777"))

    def test_totals(self):
        data = monthly_insights(self.user, date(2026, 9, 1))
        self.assertEqual(
            (data["month"], data["income"], data["expenses"], data["net"], data["previous_month_expenses"]),
            ("2026-09", "3000.00", "1325.00", "1675.00", "40.00"),
        )

    def test_by_category_sorted_with_budget(self):
        data = monthly_insights(self.user, date(2026, 9, 1))
        rows = [(r["name"], r["total"], r["count"], r["budget"]) for r in data["by_category"]]
        self.assertEqual(
            rows, [("Rent", "1200.00", 1, None), ("Dining", "120.00", 2, "100.00"), ("Uncategorized", "5.00", 1, None)]
        )
        self.assertEqual(
            data["budgets"],
            [{"category_id": self.dining.id, "name": "Dining", "budgeted": "100.00", "spent": "120.00", "over": True}],
        )

    def test_daily_series_is_zero_filled_up_to_today(self):
        daily = monthly_insights(self.user, date(2026, 9, 1))["daily"]
        self.assertEqual(len(daily), 15)
        self.assertEqual(daily[0], {"date": "2026-09-01", "expenses": "1200.00"})
        self.assertEqual(daily[1], {"date": "2026-09-02", "expenses": "0.00"})
        self.assertEqual(daily[2]["expenses"], "120.00")

    def test_past_month_has_every_day(self):
        self.assertEqual(len(monthly_insights(self.user, date(2026, 8, 1))["daily"]), 31)

    def test_six_month_trend(self):
        trend = monthly_insights(self.user, date(2026, 9, 1))["trend"]
        self.assertEqual([t["month"] for t in trend], ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"])
        self.assertEqual(trend[-2], {"month": "2026-08", "income": "0.00", "expenses": "40.00"})
        self.assertEqual(trend[-1], {"month": "2026-09", "income": "3000.00", "expenses": "1325.00"})

    def test_top_merchants(self):
        top = monthly_insights(self.user, date(2026, 9, 1))["top_merchants"]
        self.assertEqual(top[:2], [
            {"description": "Rent", "total": "1200.00", "count": 1},
            {"description": "Sushi", "total": "120.00", "count": 2},
        ])


class InsightsApiTests(APITestCase):
    def test_requires_auth_and_validates_month(self):
        self.assertEqual(self.client.get("/api/budget/insights/").status_code, 403)
        self.client.force_authenticate(get_user_model().objects.create_user("alice"))
        self.assertEqual(self.client.get("/api/budget/insights/?month=September").status_code, 400)
        response = self.client.get("/api/budget/insights/?month=2026-02")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["month"], "2026-02")
        self.assertEqual(len(response.json()["daily"]), 28)
