"""Recurring payments: working out which costs repeat, whether they're fixed
or variable, and posting each occurrence as a Transaction when it falls due."""

import calendar
from datetime import date, timedelta

from ..models import RecurringTransaction, Transaction

Frequency = RecurringTransaction.Frequency
CostType = Transaction.CostType

# Categories whose cost is the same every period.
FIXED_CATEGORIES = {"Housing", "Subscriptions & Entertainment", "Insurance"}
# Categories that normally repeat monthly even when the user doesn't say so
# (utilities repeat but their amount changes, so they're variable).
REPEATING_CATEGORIES = FIXED_CATEGORIES | {"Utilities"}
# Words that mean "this repeats" in a description that has no category yet.
_REPEATING_WORDS = (
    "subscription", "membership", "rent", "mortgage", "insurance", "premium", "installment", "emi", "tuition",
)


def classify_cost(category_name: str | None, description: str, frequency: str | None, one_time: bool):
    """(cost_type, frequency) for a new expense. An explicit frequency or
    "one time" from the user wins; otherwise the kind of cost decides:
    rent, subscriptions and insurance repeat monthly at a fixed amount,
    utilities repeat at a varying amount, everything else is a one-off
    variable cost."""
    name = category_name or ""
    text = description.lower()
    repeats_by_nature = name in REPEATING_CATEGORIES or any(word in text for word in _REPEATING_WORDS)
    fixed = name in FIXED_CATEGORIES or (not name and repeats_by_nature)
    cost_type = CostType.FIXED if fixed else CostType.VARIABLE
    if one_time:
        return cost_type, None
    if frequency:
        return cost_type, frequency
    return cost_type, (Frequency.MONTHLY if repeats_by_nature else None)


def advance(current: date, frequency: str, anchor_day: int) -> date:
    """The occurrence after `current`; monthly/yearly keep the original day
    of the month where the month is long enough (Jan 31 -> Feb 28 -> Mar 31)."""
    if frequency == Frequency.WEEKLY:
        return current + timedelta(weeks=1)
    if frequency == Frequency.BIWEEKLY:
        return current + timedelta(weeks=2)
    months = 12 if frequency == Frequency.YEARLY else 1
    month_index = current.year * 12 + current.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    return date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))


def post_due(recurring: RecurringTransaction, today: date | None = None) -> int:
    """Creates a Transaction for every occurrence up to today; returns how many."""
    today = today or date.today()
    posted = 0
    while recurring.is_active and recurring.next_date <= today:
        if recurring.end_date and recurring.next_date > recurring.end_date:
            recurring.is_active = False
            break
        Transaction.objects.create(
            account=recurring.account,
            date=recurring.next_date,
            description=recurring.description,
            amount=recurring.amount,
            category=recurring.category,
            category_source=Transaction.CategorySource.MANUAL if recurring.category_id else "",
            cost_type=recurring.cost_type,
            recurring=recurring,
            source=Transaction.Source.RECURRING,
        )
        posted += 1
        recurring.next_date = advance(recurring.next_date, recurring.frequency, recurring.start_date.day)
    recurring.save()
    return posted


def post_all_due(today: date | None = None) -> int:
    return sum(post_due(r, today) for r in RecurringTransaction.objects.filter(is_active=True))
