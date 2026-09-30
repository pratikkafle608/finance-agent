from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth

from ..models import Budget, Transaction

TREND_MONTHS = 6
TOP_MERCHANTS = 5


def _shift_month(month: date, delta: int) -> date:
    index = month.year * 12 + month.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


def _money(value) -> str:
    return str((value or Decimal("0")).quantize(Decimal("0.01")))


def _totals(queryset) -> tuple[Decimal, Decimal]:
    income = queryset.filter(amount__gt=0).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    expenses = -(queryset.filter(amount__lt=0).aggregate(total=Sum("amount"))["total"] or Decimal("0"))
    return income, expenses


def monthly_insights(user, month: date) -> dict:
    """Everything the spending dashboard shows for one calendar month.
    Expenses are negative amounts; they're reported as positive totals.
    """
    month = month.replace(day=1)
    next_month = _shift_month(month, 1)
    transactions = Transaction.objects.filter(account__owner=user)
    in_month = transactions.filter(date__gte=month, date__lt=next_month)
    expenses_in_month = in_month.filter(amount__lt=0)

    income, expenses = _totals(in_month)
    _, previous_expenses = _totals(transactions.filter(date__gte=_shift_month(month, -1), date__lt=month))

    budgets = {
        b.category_id: b.amount for b in Budget.objects.filter(owner=user, month=month)
    }
    by_category = [
        {
            "category_id": row["category"],
            "name": row["category__name"] or "Uncategorized",
            "total": _money(-row["total"]),
            "count": row["count"],
            "budget": _money(budgets[row["category"]]) if row["category"] in budgets else None,
        }
        for row in expenses_in_month.values("category", "category__name")
        .annotate(total=Sum("amount"), count=Count("id"))
        .order_by("total")
    ]

    spent_by_category = {row["category_id"]: Decimal(row["total"]) for row in by_category}
    budget_status = [
        {
            "category_id": budget.category_id,
            "name": budget.category.name,
            "budgeted": _money(budget.amount),
            "spent": _money(spent_by_category.get(budget.category_id)),
            "over": spent_by_category.get(budget.category_id, Decimal("0")) > budget.amount,
        }
        for budget in Budget.objects.filter(owner=user, month=month).select_related("category")
    ]

    # One point per day of the month (up to today for the current month),
    # zero-filled so the chart has no gaps.
    per_day = {row["date"]: -row["total"] for row in expenses_in_month.values("date").annotate(total=Sum("amount"))}
    last_day = min(date(month.year, month.month, monthrange(month.year, month.month)[1]), max(date.today(), month))
    daily = []
    day = month
    while day <= last_day:
        daily.append({"date": day.isoformat(), "expenses": _money(per_day.get(day))})
        day += timedelta(days=1)

    trend_start = _shift_month(month, -(TREND_MONTHS - 1))
    trend_rows = {}
    for row in (
        transactions.filter(date__gte=trend_start, date__lt=next_month)
        .annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(
            income=Sum("amount", filter=Q(amount__gt=0)),
            expenses=Sum("amount", filter=Q(amount__lt=0)),
        )
    ):
        key = row["month"].date() if hasattr(row["month"], "date") else row["month"]
        trend_rows[key] = row
    trend = []
    for offset in range(TREND_MONTHS):
        key = _shift_month(trend_start, offset)
        row = trend_rows.get(key, {})
        trend.append(
            {
                "month": key.strftime("%Y-%m"),
                "income": _money(row.get("income")),
                "expenses": _money(-(row.get("expenses") or Decimal("0"))),
            }
        )

    top_merchants = [
        {"description": row["description"], "total": _money(-row["total"]), "count": row["count"]}
        for row in expenses_in_month.values("description")
        .annotate(total=Sum("amount"), count=Count("id"))
        .order_by("total")[:TOP_MERCHANTS]
    ]

    return {
        "month": month.strftime("%Y-%m"),
        "income": _money(income),
        "expenses": _money(expenses),
        "net": _money(income - expenses),
        "previous_month_expenses": _money(previous_expenses),
        "by_category": by_category,
        "budgets": budget_status,
        "daily": daily,
        "trend": trend,
        "top_merchants": top_merchants,
    }

