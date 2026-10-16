"""Chat commands that change the user's transactions: "add a $15.49 Netflix
subscription" and "change my Netflix to $17.99".

Parsing is done in code, not by the small language model, so an amount or date
is never misread; the reply is written here too. Fixed vs variable cost, and
whether a payment repeats, come from the category the categorizer picks
(see budget.services.recurring.classify_cost) unless the user says otherwise.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from accounts.models import Account
from budget.models import Category, RecurringTransaction, Transaction
from budget.services.categorization import Categorizer
from budget.services.merchant import merchant_key, normalize_text
from budget.services.recurring import advance, classify_cost, post_due

Frequency = RecurringTransaction.Frequency
CostType = Transaction.CostType

_AMOUNT = re.compile(r"(?<![\w.])\$?\s?(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?![\w])")
_FREQUENCIES = [
    (Frequency.BIWEEKLY, re.compile(r"\b(bi-?weekly|every (two|2) weeks|fortnightly)\b", re.I)),
    (Frequency.WEEKLY, re.compile(r"\b(weekly|every week|each week|per week|a week)\b", re.I)),
    (Frequency.YEARLY, re.compile(r"\b(yearly|annual(ly)?|every year|each year|per year|a year)\b", re.I)),
    (Frequency.MONTHLY, re.compile(r"\b(monthly|every month|each month|per month|a month|recurring)\b", re.I)),
]
_ONE_TIME = re.compile(r"\b(one[- ]?time|once|single)\b", re.I)
_INCOME = re.compile(r"\b(income|salary|paycheck|received|deposit|refund|got paid|earned)\b", re.I)
_FIXED = re.compile(r"\bfixed\b", re.I)
_VARIABLE = re.compile(r"\bvariable\b", re.I)
_MONTHS = {name: i for i, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DATE_PHRASES = [
    re.compile(r"\b(?:on\s+)?(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(?:on\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", re.I),
    re.compile(r"\b(\d+)\s+days?\s+ago\b", re.I),
    re.compile(r"\b(yesterday|today)\b", re.I),
]
_COMMAND_WORDS = re.compile(
    r"\b(add|log|record|track|enter|create|i\s+paid|i\s+bought|new|a|an|the|my|me|please|transaction|expense|"
    r"payment|charge|purchase|bill|cost|costing|of|for|on|at|to|that|is|it|as|fixed|variable|cost|every|each)\b",
    re.I,
)


@dataclass
class Outcome:
    reply: str
    changed: bool = True


def _money(value: Decimal) -> str:
    return f"${abs(value):,.2f}"


def _pull_amount(text: str):
    for match in _AMOUNT.finditer(text):
        # A bare "2" in "every 2 weeks" or a day-of-month isn't the price.
        digits = match.group(1).replace(",", "")
        before = text[: match.start()].rstrip().lower()
        after = text[match.end():].lstrip().lower()
        if "$" not in match.group(0) and (after.startswith(("day", "week", "month", "year")) or before.endswith("every")):
            continue
        try:
            amount = Decimal(digits)
        except InvalidOperation:
            continue
        return amount, text[: match.start()] + " " + text[match.end():]
    return None, text


def _pull_date(text: str, today: date):
    for index, pattern in enumerate(_DATE_PHRASES):
        match = pattern.search(text)
        if not match:
            continue
        rest = text[: match.start()] + " " + text[match.end():]
        try:
            if index == 0:
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), rest
            if index == 1:
                year = int(match.group(3)) if match.group(3) else today.year
                found = date(year, _MONTHS[match.group(1).lower()[:3]], int(match.group(2)))
                if not match.group(3) and found > today:
                    found = found.replace(year=year - 1)
                return found, rest
            if index == 2:
                return today - timedelta(days=int(match.group(1))), rest
            return today - timedelta(days=1 if match.group(1).lower() == "yesterday" else 0), rest
        except ValueError:
            return None, text
    return today, text


def _pull_frequency(text: str):
    if _ONE_TIME.search(text):
        return None, True, _ONE_TIME.sub(" ", text)
    for frequency, pattern in _FREQUENCIES:
        if pattern.search(text):
            return frequency, False, pattern.sub(" ", text)
    return None, False, text


def _default_account(user) -> Account:
    account = Account.objects.filter(owner=user, is_active=True).order_by("id").first()
    return account or Account.objects.create(owner=user, name="Cash", account_type=Account.AccountType.CASH)


def _clean_description(text: str) -> str:
    text = _COMMAND_WORDS.sub(" ", text)
    text = re.sub(r"[^\w&'@.+ -]", " ", text)
    words = text.split()
    return " ".join(w if w.isupper() or any(c.isupper() for c in w) else w.capitalize() for w in words)[:255]


def add_transaction(user, message: str, today: date | None = None) -> Outcome:
    today = today or date.today()
    amount, rest = _pull_amount(message)
    if amount is None or amount == 0:
        return Outcome("I need an amount to add that, for example: add $15.49 Netflix subscription monthly.", False)
    when, rest = _pull_date(rest, today)
    if when is None:
        return Outcome("I couldn't read that date. Try 2026-10-03, \"oct 3\", \"yesterday\" or \"5 days ago\".", False)
    frequency, one_time, rest = _pull_frequency(rest)
    if re.search(r"\d", rest) or len(rest.split()) > 12:
        return Outcome(
            "That looks like more than one transaction, or it has extra numbers. "
            "Add them one at a time, e.g. \"add $20 Claude Pro subscription monthly\".", False)
    forced_fixed, forced_variable = bool(_FIXED.search(rest)), bool(_VARIABLE.search(rest))
    is_income = bool(_INCOME.search(rest))
    description = _clean_description(rest)
    if not description:
        return Outcome("What was it for? For example: add $45 groceries at Walmart.", False)

    signed = amount if is_income else -amount
    suggestion = Categorizer(user).suggest(description, signed)
    category = suggestion.category
    if is_income:
        cost_type, frequency = CostType.NONE, (None if one_time else frequency)
    else:
        cost_type, frequency = classify_cost(category.name if category else None, description, frequency, one_time)
        if forced_fixed:
            cost_type = CostType.FIXED
        elif forced_variable:
            cost_type = CostType.VARIABLE

    account = _default_account(user)
    label = f"{description}: {'+' if is_income else '-'}{_money(amount)}"
    category_text = f" in {category.name}" if category else ""
    if frequency:
        recurring = RecurringTransaction.objects.create(
            account=account, description=description, amount=signed, category=category, cost_type=cost_type,
            frequency=frequency, start_date=when, next_date=when,
        )
        posted = post_due(recurring, today)
        later = f"; next one is {recurring.next_date:%b %d, %Y}"
        kind = f"{cost_type} cost, " if cost_type else ""
        return Outcome(
            f"Added **{label}**{category_text} as a recurring {kind}{Frequency(frequency).label.lower()} payment "
            f"starting {when:%b %d, %Y}. {posted} posted so far{later}."
        )
    Transaction.objects.create(
        account=account, date=when, description=description, amount=signed, category=category,
        category_source=suggestion.source if category else "", cost_type=cost_type, source=Transaction.Source.MANUAL,
    )
    kind = f", a {cost_type} cost" if cost_type else ""
    return Outcome(f"Added **{label}**{category_text} on {when:%b %d, %Y}{kind} (one-time).")


# -- updating -----------------------------------------------------------------

_UPDATE_VERB = re.compile(r"\b(update|change|edit|set|correct|fix|modify|cancel|stop|end|pause)\b", re.I)
_TARGET_WORD = re.compile(r"\b(transactions?|subscriptions?|payments?|bills?|charges?|expenses?|recurring)\b", re.I)
_CANCEL = re.compile(r"\b(cancel|stop|end|pause)\b", re.I)
_TO_AMOUNT = re.compile(r"\bto\s+\$?\s?(\d[\d,]*(?:\.\d{1,2})?)\b", re.I)
_TO_WORDS = re.compile(r"\b(?:category|categor\w+)?\s*(?:to|as|into)\s+([a-z&][a-z& ]*?)\s*$", re.I)


def _find_target(user, message: str):
    """The recurring payment or transaction the message names: the longest
    merchant (by its normalized key) that appears in the message."""
    text = " " + normalize_text(message) + " "
    best, best_len = None, 0
    for recurring in RecurringTransaction.objects.filter(account__owner=user, is_active=True):
        key = merchant_key(recurring.description)
        if key and f" {key} " in text and len(key) > best_len:
            best, best_len = recurring, len(key)
    if best:
        return best
    seen = set()
    for transaction in Transaction.objects.filter(account__owner=user).order_by("-date", "-id")[:500]:
        key = transaction.merchant_key
        if key in seen or not key:
            continue
        seen.add(key)
        if f" {key} " in text and len(key) > best_len:
            best, best_len = transaction, len(key)
    return best


def _category_named(user, name: str) -> Category | None:
    name = name.strip().lower()
    return next((c for c in Category.objects.filter(owner=user) if c.name.lower() == name), None)


def update_transaction(user, message: str, today: date | None = None) -> Outcome:
    today = today or date.today()
    target = _find_target(user, message)
    if target is None:
        return Outcome("I couldn't tell which transaction you mean. Name the merchant, e.g. \"change my Netflix to $17.99\".", False)
    is_recurring = isinstance(target, RecurringTransaction)
    name = target.description
    changes = []

    if _CANCEL.search(message):
        if not is_recurring:
            return Outcome(f"**{name}** is a one-time payment, so there's nothing to cancel.", False)
        target.is_active = False
        target.end_date = today
        target.save()
        return Outcome(f"Cancelled the recurring **{name}**. Past payments stay in your history.")

    amount_match = _TO_AMOUNT.search(message)
    if amount_match:
        new_amount = Decimal(amount_match.group(1).replace(",", ""))
        target.amount = -new_amount if target.amount < 0 else new_amount
        changes.append(f"amount to {_money(target.amount)}")
    if _FIXED.search(message):
        target.cost_type = CostType.FIXED
        changes.append("cost type to fixed")
    elif _VARIABLE.search(message):
        target.cost_type = CostType.VARIABLE
        changes.append("cost type to variable")
    if is_recurring:
        for frequency, pattern in _FREQUENCIES:
            if pattern.search(message) and target.frequency != frequency:
                target.frequency = frequency
                target.next_date = advance(today, frequency, today.day) if target.next_date <= today else target.next_date
                changes.append(f"frequency to {Frequency(frequency).label.lower()}")
                break
    words = _TO_WORDS.search(message.strip().rstrip("."))
    if words and not amount_match:
        category = _category_named(user, words.group(1))
        if category:
            target.category = category
            if not is_recurring:
                target.category_source = Transaction.CategorySource.MANUAL
            changes.append(f"category to {category.name}")

    if not changes:
        return Outcome(f"I found **{name}** but not what to change. Say e.g. \"change {name} to $20\", \"make it fixed\" or \"set category to Dining\".", False)
    target.save()
    if is_recurring and amount_match:
        # Occurrences already posted keep the old amount; the new one applies from the next.
        note = " It applies to future payments; past ones keep their amount."
    else:
        note = ""
    return Outcome(f"Updated **{name}**: {', '.join(changes)}.{note}")
