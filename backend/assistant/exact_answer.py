"""Answers plain questions about the user's own figures without the model.

"How much did I spend on dining in September?" has one right answer, already
computed for the prompt, yet the small model regularly quotes a neighbouring
figure instead. When every word of a question is understood, the figure is
given directly, saying what was counted. Anything else - a word not known
here, a comparison, a request for advice - returns None and goes to the model.
"""

import re
from datetime import date

import pandas as pd

from accounts.models import Account
from budget.services.merchant import normalize_text

from .finance_data import (
    _LAST_N_RE,
    _MONTH_RE,
    QuestionFilter,
    apply_filter,
    load_transactions,
    money,
    parse_period,
    parse_question,
)

SOURCE_NOTE = "\n\n_Calculated directly from your records._"
OTHER_CATEGORIES_SHOWN = 2
# Shorter words match too many unrelated descriptions.
MERCHANT_MIN_LENGTH = 4

_PERIOD_RES = [
    _LAST_N_RE,
    re.compile(r"\b(?:this|current|last|previous|past) month\b|\b(?:this|last) (?:year|week)\b|\byesterday\b|\btoday\b"),
    _MONTH_RE,
    re.compile(r"\b(?:in|during|for)\s+20\d\d\b"),
]
# "Since August" is more than August, which is all parse_period reads.
_OPEN_ENDED_RE = re.compile(r"\b(?:since|from|until|through|to) " + _MONTH_RE.pattern.split(r"\s+)?", 1)[1])
_FILLER = {"so", "please", "tell", "me", "show", "the", "my", "i", "of", "money"}
_SPENT_RE = re.compile(r"\bhow much\b.*\b(?:did|have|ve)\b.*\b(?:spend|spent|pay|paid)\b|\btotal (?:spending|expenses)\b")
_SPENT_WORDS = _FILLER | {
    "how", "much", "did", "have", "ve", "spend", "spent", "pay", "paid", "total", "in", "on", "at", "for", "to", "during",
    "and", "far", "altogether", "overall", "what", "is", "was", "were", "are", "spending", "expenses",
}  # fmt: skip
_TOP_RE = re.compile(
    r"\b(?:biggest|largest|highest|top)\b.*\bcategory\b|\bspend (?:the )?most(?: money)? on\b|\bmost of my money (?:go|going)\b"
)
_TOP_WORDS = _FILLER | {
    "what", "whats", "s", "is", "was", "which", "where", "do", "did", "does", "biggest", "largest", "highest", "top", "most",
    "spending", "spend", "expense", "category", "on", "in", "for", "during", "go", "going", "overall",
}  # fmt: skip
_LARGEST_RE = re.compile(r"\b(?:biggest|largest|highest|most expensive)\b.*\b(?:expense|purchase|charge)\b")
_LARGEST_WORDS = _FILLER | {
    "what", "whats", "s", "is", "was", "which", "biggest", "largest", "highest", "most", "expensive", "single", "one",
    "expense", "purchase", "charge", "in", "for", "during", "did", "make",
}  # fmt: skip
_WHICH_MONTH_RE = re.compile(r"\bspend more\b.*\bor\b")
_WHICH_MONTH_WORDS = _FILLER | {"did", "spend", "more", "in", "or", "during"}
_BALANCE_RE = re.compile(r"\bbalances?\b|\bhow much money do i have\b")
_BALANCE_WORDS = _FILLER | {
    "what", "whats", "s", "is", "are", "current", "account", "accounts", "balance", "balances", "right", "now", "how",
    "much", "do", "have",
}  # fmt: skip


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text)


def _without_period(text: str) -> tuple[str, int]:
    """The question minus its dates, and how many dates it had."""
    count = 0
    for pattern in _PERIOD_RES:
        text, removed = pattern.subn(" ", text)
        count += removed
    return text, count


def _balances(user) -> str | None:
    accounts = Account.objects.filter(owner=user, is_active=True)
    lines = [
        f"- {a.name}: {money(a.current_balance)} {a.currency}"
        + (" owed" if a.account_type == Account.AccountType.CREDIT_CARD and a.current_balance > 0 else "")
        for a in accounts
    ]
    return "Your account balances:\n" + "\n".join(lines) if lines else None


def _when(found, df: pd.DataFrame) -> str:
    if not found.period:
        return f"across all your records ({df['date'].min():%Y-%m-%d} to {df['date'].max():%Y-%m-%d})"
    if found.period[0].isdigit() and "-" in found.period:  # a single day
        return f"on {found.period}"
    if found.period.endswith("so far") or not found.period.startswith(("this", "last")):
        return f"in {found.period}"
    return found.period


def _spent(df, found, rest: str) -> str | None:
    for category in found.categories:
        # Only the category's own name: "gas" is part of Transportation, not all of it.
        name = " ".join(_words(normalize_text(category)))
        rest, named = re.subn(rf"\b{re.escape(name)}s?\b", " ", " ".join(_words(rest)))
        if not named:
            return None
    unknown = [word for word in _words(rest) if word not in _SPENT_WORDS]
    if unknown and (len(unknown) > 1 or unknown != found.terms or len(unknown[0]) < MERCHANT_MIN_LENGTH):
        return None
    if found.terms and not unknown:
        return None
    found.direction = "out"
    matched = apply_filter(df, found)
    subject = [" and ".join(found.categories)] if found.categories else []
    subject += [f'transactions mentioning "{term}"' for term in found.terms]
    on = f" on {' '.join(subject)}" if subject else ""
    if matched.empty:
        return f"I found no spending{on} {_when(found, df)}."
    count = f"{len(matched)} transaction{'' if len(matched) == 1 else 's'}"
    text = f"You spent **${money(-matched['amount'].sum())}**{on} {_when(found, df)}, over {count}."
    if not subject and df["transfer"].any():
        text += " Transfers and card payments aren't counted."
    return text


def _top_category(df, found) -> str | None:
    if found.categories or found.terms:
        return None
    found.direction = "out"
    spending = apply_filter(df, found)
    totals = (-spending.groupby("category")["amount"].sum()).sort_values(ascending=False)
    named = totals.drop("Uncategorized", errors="ignore")
    if named.empty:
        return None
    text = (
        f"Your biggest spending category {_when(found, df)} is **{named.index[0]}**: ${money(named.iloc[0])}, "
        f"{named.iloc[0] / totals.sum():.0%} of what you spent."
    )
    others = [f"{name} (${money(value)})" for name, value in named.iloc[1 : 1 + OTHER_CATEGORIES_SHOWN].items()]
    if others:
        text += f" Next: {', '.join(others)}."
    if "Uncategorized" in totals:
        text += f" Another ${money(totals['Uncategorized'])} has no category yet."
    return text


def _largest_expense(df, found) -> str | None:
    if found.categories or found.terms:
        return None
    found.direction, found.min_amount, found.max_amount = "out", None, None
    matched = apply_filter(df, found)
    if matched.empty:
        return None
    row = matched.loc[matched["amount"].idxmin()]
    return (
        f"Your largest single expense {_when(found, df)} was **${money(-row.amount)}** at {row.description} "
        f"on {row.date:%Y-%m-%d}."
    )


def _which_month(df, text: str, today: date) -> str | None:
    """ "Did I spend more in October or November 2026?" """
    if not set(_words(_without_period(text)[0])) <= _WHICH_MONTH_WORDS:
        return None
    named = [(match[2], match[3]) for match in _MONTH_RE.finditer(text)]
    relative = re.findall(r"\b(?:this|last) month\b", text)
    if len(named) + len(relative) != 2:
        return None
    # A year said once covers both months.
    shared_year = next((year for _, year in named if year), "")
    periods = relative + [f"in {name} {year or shared_year}".strip() for name, year in named]
    totals = []
    for period in periods:
        start, end, label = parse_period(period, today)
        totals.append((label, -apply_filter(df, QuestionFilter(start=start, end=end, direction="out"))["amount"].sum()))
    (more, high), (less, low) = sorted(totals, key=lambda item: -item[1])
    if more == less:
        return None
    if round(high, 2) == round(low, 2):
        return f"You spent the same in {more} and {less}: **${money(high)}**."
    return f"You spent more in **{more}**: ${money(high)}, against ${money(low)} in {less} (${money(high - low)} more)."


def exact_answer(user, question: str, previous_question: str = "", today: date | None = None) -> str | None:
    text = normalize_text(question)
    if _BALANCE_RE.search(text) and set(_words(text)) <= _BALANCE_WORDS:
        answer = _balances(user)
        return answer + SOURCE_NOTE if answer else None

    top, spent = _TOP_RE.search(text), _SPENT_RE.search(text)
    largest, which_month = _LARGEST_RE.search(text), _WHICH_MONTH_RE.search(text)
    if not (top or spent or largest or which_month):
        return None
    rest, periods = _without_period(text)
    known = _TOP_WORDS if top else _LARGEST_WORDS if largest else None
    if _OPEN_ENDED_RE.search(text) or (periods > 1 and not which_month) or (known and not set(_words(rest)) <= known):
        return None
    today = today or date.today()
    df = load_transactions(user)
    if df.empty or (df["amount"] >= 0).all():
        return None
    if which_month:
        answer = _which_month(df, text, today)
        return answer + SOURCE_NOTE if answer else None
    found = parse_question(question, df, today)
    if bool(periods) != bool(found.start) or found.min_amount is not None or found.max_amount is not None:
        return None
    if previous_question and found.start is None and not found.terms:
        # Same rule as the model's context: a follow-up keeps the period.
        found.start, found.end, found.period = parse_period(normalize_text(previous_question), today)
    if top or largest:
        answer = (_top_category if top else _largest_expense)(df, found)
    else:
        answer = _spent(df, found, rest)
    return answer + SOURCE_NOTE if answer else None
