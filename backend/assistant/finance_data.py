"""The user's own transactions, prepared for the assistant to answer from.

The model (deepseek-r1:1.5b by default) reads tables well but adds up
numbers badly, so everything it might need to total is computed here with
pandas: monthly and per-category totals, top merchants, recurring charges.
On top of that it gets raw rows: every transaction when the history is
small enough to fit (ASSISTANT_FULL_DATA_ROWS), otherwise the ones the
question is about (a month, a category, a merchant, an amount range...),
with their totals worked out.
"""

import re
from decimal import Decimal
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd
from django.conf import settings
from rapidfuzz import fuzz, process

from budget.models import Transaction
from budget.services.categorization import catalog_match
from budget.services.category_catalog import CATALOG
from budget.services.merchant import normalize_text

# Rows cost prompt-processing time; the totals above them carry the figures.
MAX_MATCHING_ROWS = 15
RECENT_ROWS = 15
TRANSFER_CATEGORIES = {"transfers", "transfer"}
TOP_MERCHANTS = 10
LARGEST_EXPENSES = 5

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}  # fmt: skip
_MONTH_RE = re.compile(
    r"\b(?:(in|during|for|of|since|from|until|through|to|and|vs|versus)\s+)?("
    + "|".join(sorted(_MONTHS, key=len, reverse=True))
    + r")\b(?:\s+(20\d\d))?"
)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12}
_LAST_N_RE = re.compile(r"\b(?:last|past|previous)\s+(\d+|" + "|".join(_NUMBER_WORDS) + r")\s+(day|week|month|year)s?\b")
_MIN_AMOUNT_RE = re.compile(r"\b(?:over|above|more than|greater than|at least|bigger than|larger than)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)")
_MAX_AMOUNT_RE = re.compile(r"\b(?:under|below|less than|at most|smaller than|cheaper than)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)")
_OUT_WORDS = re.compile(r"\b(spen[dt]|spending|expenses?|cost|costs|paid|pay|bought|buy|purchases?|charges?|outflow|bills?)\b")
_IN_WORDS = re.compile(r"\b(income|earn(ed|ings)?|salary|paycheck|deposits?|received|refunds?|inflow|got paid|paid me)\b")
_LARGEST_WORDS = re.compile(r"\b(largest|biggest|most expensive|highest|top|priciest)\b")

# Words that never name a merchant, so "how much did I spend on food last
# month" doesn't go looking for a store called "much" or "month".
_STOPWORDS = set(
    """
    a about above after again all also am an and any are as at be been before below between both but by can
    could did do does doing down during each few for from further had has have having he her here hers him
    his how i if in into is it its just me more most my no nor not now of off on once only or other our out
    over own same she should so some such than that the their them then there these they this those through
    to too under until up very was we were what when where which while who whom why will with would you your
    much many money total totals amount amounts spend spent spending expense expenses income cost costs paid
    pay month months year years week weeks day days today yesterday last past previous this current next
    transaction transactions purchase purchases charge charges payment payments bought buy average monthly
    compare compared versus show list tell give find biggest largest smallest top most least highest lowest
    category categories merchant merchants where went going doing budget budgets save saving savings afford
    could should would much often times time since ever overall break breakdown summary summarize trend
    trends usually typically recurring subscription subscriptions habits plan financial finances finance
    over under above below more less than dollars dollar usd per each every card credit debit account
    accounts checking bank balance balances need want help good well able enough advice tips reduce cut lot
    afford doing going spend spends spent like look looks into against vs versus whole based data please
    """.split()
)


def money(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,.2f}"


def load_transactions(user) -> pd.DataFrame:
    rows = Transaction.objects.filter(account__owner=user).values_list(
        "date", "time", "description", "merchant_key", "amount", "category__name", "account__name"
    )
    columns = ["date", "time", "description", "merchant_key", "amount", "category", "account"]
    df = pd.DataFrame(list(rows), columns=columns)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"])
    df["amount"] = df["amount"].astype(float)
    # Uncategorized rows get the built-in catalog's guess (in memory only), so
    # "how much on dining?" works before the user has categorized anything.
    df["guessed"] = df["category"].isna()
    df["category"] = [
        category if pd.notna(category) else (match.name if (match := catalog_match(d, Decimal(str(a)))) else "Uncategorized")
        for category, d, a in zip(df["category"], df["description"], df["amount"])
    ]
    df.loc[df["category"] == "Uncategorized", "guessed"] = False
    # Card payments and moves between accounts are neither spending nor income.
    df["transfer"] = df["category"].str.lower().isin(TRANSFER_CATEGORIES)
    df["month"] = df["date"].dt.to_period("M")
    df["merchant"] = df["merchant_key"].where(df["merchant_key"] != "", df["description"].str.lower().str[:30])
    df["search"] = df["description"].str.lower().str.replace(r"[^a-z0-9]+", "", regex=True)
    return df.sort_values(["date", "description"], kind="stable").reset_index(drop=True)


# --- whole-history overview --------------------------------------------------


def _flows(df: pd.DataFrame) -> pd.DataFrame:
    """Real income and spending: everything except transfers."""
    return df[~df["transfer"]]


def _coverage(df: pd.DataFrame) -> str:
    accounts = ", ".join(sorted(df["account"].unique()))
    uncategorized = int((df["category"] == "Uncategorized").sum())
    guessed = int(df["guessed"].sum())
    text = (
        f"Data on file: {len(df)} transactions from {df['date'].min():%Y-%m-%d} to {df['date'].max():%Y-%m-%d} "
        f"in {df['month'].nunique()} month(s), accounts: {accounts}. "
        "Negative amounts are money out, positive amounts are money in."
    )
    if guessed:
        text += f" Categories marked * ({guessed} transactions) are guessed from the description."
    if uncategorized:
        text += f" {uncategorized} transactions have no category."
    transfers = df[df["transfer"]]
    if not transfers.empty:
        text += (
            f" {len(transfers)} transfers/card payments (out {money(-transfers.loc[transfers.amount < 0, 'amount'].sum())}, "
            f"in {money(transfers.loc[transfers.amount > 0, 'amount'].sum())}) are excluded from income and spending."
        )
    return text


def _monthly_table(df: pd.DataFrame) -> str:
    grouped = _flows(df).groupby("month")["amount"]
    table = pd.DataFrame(
        {
            "income": grouped.apply(lambda s: s[s > 0].sum()),
            "spending": grouped.apply(lambda s: -s[s < 0].sum()),
            "count": grouped.size(),
        }
    )
    table["net"] = table["income"] - table["spending"]
    lines = ["Month | Income | Spending | Net | Transactions"]
    for month, row in table.iterrows():
        lines.append(f"{month} | {money(row.income)} | {money(row.spending)} | {money(row.net)} | {int(row['count'])}")
    months = len(table)
    lines.append(
        f"Average per month over {months} month(s): income {money(table['income'].mean())}, "
        f"spending {money(table['spending'].mean())}, net {money(table['net'].mean())}"
    )
    total_income = table["income"].sum()
    # A rate against near-zero income (a card-only export) means nothing.
    if total_income > 0.1 * table["spending"].sum():
        lines.append(f"Savings rate over the whole period: {table['net'].sum() / total_income:.0%} of income kept")
    return "Monthly cash flow:\n" + "\n".join(lines)


def _category_table(df: pd.DataFrame) -> str:
    spending = _flows(df)[lambda d: d["amount"] < 0]
    if spending.empty:
        return "No spending recorded."
    months = df["month"].nunique()
    latest = df["month"].max()
    by_category = spending.groupby("category")["amount"].agg(total="sum", count="size")
    by_category["total"] = -by_category["total"]
    latest_totals = -spending[spending["month"] == latest].groupby("category")["amount"].sum()
    by_category = by_category.sort_values("total", ascending=False)
    grand_total = by_category["total"].sum()
    lines = [f"Category | Total spent | Share | Monthly average | Count | In {latest}"]
    for name, row in by_category.iterrows():
        lines.append(
            f"{name} | {money(row.total)} | {row.total / grand_total:.0%} | {money(row.total / months)} | "
            f"{int(row['count'])} | {money(latest_totals.get(name, 0.0))}"
        )
    return "Spending by category (whole period):\n" + "\n".join(lines)


def _top_merchants(df: pd.DataFrame) -> str:
    spending = _flows(df)[lambda d: d["amount"] < 0]
    if spending.empty:
        return ""
    grouped = spending.groupby("merchant").agg(
        total=("amount", "sum"), visits=("amount", "size"), category=("category", "first"), example=("description", "first")
    )
    grouped["total"] = -grouped["total"]
    lines = [
        f"- {row.example} ({row.category}): {money(row.total)} over {row.visits} transaction(s)"
        for _, row in grouped.sort_values("total", ascending=False).head(TOP_MERCHANTS).iterrows()
    ]
    return "Top merchants by spending:\n" + "\n".join(lines)


def _income_sources(df: pd.DataFrame) -> str:
    income = _flows(df)[lambda d: d["amount"] > 0]
    if income.empty:
        return "No income recorded."
    grouped = income.groupby("merchant").agg(total=("amount", "sum"), count=("amount", "size"), example=("description", "first"))
    lines = [
        f"- {row.example}: {money(row.total)} over {row['count']} deposit(s)"
        for _, row in grouped.sort_values("total", ascending=False).head(5).iterrows()
    ]
    return "Income sources:\n" + "\n".join(lines)


def recurring_charges(df: pd.DataFrame) -> list[dict]:
    """Merchants charged in at least 2 different months (3 when the data
    spans 3+) with a steady amount: subscriptions, bills, rent."""
    spending = _flows(df)[lambda d: d["amount"] < 0]
    if spending.empty:
        return []
    min_months = 3 if df["month"].nunique() >= 3 else 2
    found = []
    for merchant, rows in spending.groupby("merchant"):
        months = rows["month"].nunique()
        amounts = -rows["amount"]
        if months < min_months or amounts.mean() == 0:
            continue
        if amounts.std(ddof=0) / amounts.mean() > 0.25:
            continue
        found.append(
            {
                "name": rows["description"].iloc[-1],
                "category": rows["category"].iloc[-1],
                "typical": float(amounts.median()),
                "months": months,
                "last": rows["date"].max().date(),
            }
        )
    return sorted(found, key=lambda item: -item["typical"])


def _recurring(df: pd.DataFrame) -> str:
    items = recurring_charges(df)
    if not items:
        return "No recurring charges detected."
    lines = [
        f"- {i['name']} ({i['category']}): about {money(i['typical'])} each time, seen in {i['months']} months, "
        f"last on {i['last']}"
        for i in items
    ]
    total = sum(i["typical"] for i in items)
    return f"Recurring charges (likely bills/subscriptions, about {money(total)} per month in total):\n" + "\n".join(lines)


def _largest_expenses(df: pd.DataFrame) -> str:
    spending = _flows(df)[lambda d: d["amount"] < 0].nsmallest(LARGEST_EXPENSES, "amount")
    if spending.empty:
        return ""
    return "Largest single expenses:\n" + "\n".join(_row(row) for _, row in spending.iterrows())


def overview(df: pd.DataFrame) -> str:
    sections = [
        _coverage(df),
        _monthly_table(df),
        _category_table(df),
        _top_merchants(df),
        _income_sources(df),
        _recurring(df),
        _largest_expenses(df),
    ]
    return "\n\n".join(section for section in sections if section)


# --- the rows a question is about -----------------------------------------


@dataclass
class QuestionFilter:
    start: date | None = None
    end: date | None = None  # inclusive
    period: str = ""
    categories: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)  # merchant/description words
    direction: str = ""  # "in", "out" or ""
    min_amount: float | None = None
    max_amount: float | None = None
    largest: bool = False

    @property
    def is_empty(self) -> bool:
        return not (self.start or self.categories or self.terms or self.direction or self.min_amount or self.max_amount)

    def describe(self) -> str:
        parts = []
        if self.period:
            parts.append(self.period)
        if self.categories:
            parts.append("category " + " or ".join(self.categories))
        if self.terms:
            parts.append("description mentions " + " or ".join(f'"{t}"' for t in self.terms))
        if self.direction:
            parts.append("money in only" if self.direction == "in" else "money out only")
        if self.min_amount is not None:
            parts.append(f"at least {money(self.min_amount)}")
        if self.max_amount is not None:
            parts.append(f"at most {money(self.max_amount)}")
        return ", ".join(parts)


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    end = (pd.Timestamp(start) + pd.offsets.MonthEnd(0)).date()
    return start, end


def parse_period(text: str, today: date) -> tuple[date | None, date | None, str]:
    """The date range a question refers to, if any."""
    if re.search(r"\b(this|current) month\b", text):
        start, end = _month_bounds(today.year, today.month)
        return start, end, f"{start:%B %Y}"
    if re.search(r"\b(last|previous|past) month\b", text):
        first = today.replace(day=1) - timedelta(days=1)
        start, end = _month_bounds(first.year, first.month)
        return start, end, f"{start:%B %Y}"
    if match := _LAST_N_RE.search(text):
        count = int(_NUMBER_WORDS.get(match[1], match[1]))
        days = {"day": 1, "week": 7, "month": 30, "year": 365}[match[2]] * count
        return today - timedelta(days=days), today, f"the last {count} {match[2]}(s)"
    if re.search(r"\bthis year\b|\bytd\b|year to date", text):
        return date(today.year, 1, 1), today, f"{today.year} so far"
    if re.search(r"\blast year\b", text):
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), str(today.year - 1)
    if re.search(r"\bthis week\b", text):
        return today - timedelta(days=today.weekday()), today, "this week"
    if re.search(r"\blast week\b", text):
        start = today - timedelta(days=today.weekday() + 7)
        return start, start + timedelta(days=6), "last week"
    if re.search(r"\byesterday\b", text):
        day = today - timedelta(days=1)
        return day, day, f"{day}"
    if re.search(r"\btoday\b", text):
        return today, today, f"{today}"

    ranges = []
    for preposition, name, year in _MONTH_RE.findall(text):
        # "may" is usually the verb unless it has a year or a preposition.
        if name == "may" and not (year or preposition):
            continue
        month = _MONTHS[name]
        if year:
            ranges.append(_month_bounds(int(year), month))
        else:
            # Without a year: the most recent such month, up to today.
            guess_year = today.year if month <= today.month else today.year - 1
            ranges.append(_month_bounds(guess_year, month))
    if ranges:
        start, end = min(r[0] for r in ranges), max(r[1] for r in ranges)
        label = f"{start:%B %Y}" if len(ranges) == 1 else f"{start:%B %Y} to {end:%B %Y}"
        return start, end, label
    if match := re.search(r"\b(?:in|during|for)\s+(20\d\d)\b", text):
        year = int(match[1])
        return date(year, 1, 1), date(year, 12, 31), str(year)
    return None, None, ""


def _category_terms(df: pd.DataFrame) -> dict[str, str]:
    """Words a question might use for each of the user's categories."""
    names = set(df["category"].unique()) - {"Uncategorized"}
    terms = {name.lower(): name for name in names}
    for entry in CATALOG:
        match = next((n for n in names if n.lower() in {entry.name.lower(), *entry.aliases}), None)
        if match:
            for word in (entry.name, *entry.aliases):
                terms.setdefault(word.lower(), match)
    terms.setdefault("uncategorized", "Uncategorized")
    return terms


def parse_question(question: str, df: pd.DataFrame, today: date) -> QuestionFilter:
    text = normalize_text(question)
    start, end, period = parse_period(text, today)
    found = QuestionFilter(start=start, end=end, period=period)

    consumed = set()
    for term, category in sorted(_category_terms(df).items(), key=lambda item: -len(item[0])):
        pattern = rf"(?<![a-z]){re.escape(term)}s?(?![a-z])"
        if re.search(pattern, text) and category not in found.categories:
            found.categories.append(category)
            consumed.update(term.split())

    month_words = set(_MONTHS)
    description_words = None
    for word in re.findall(r"[a-z0-9&']{3,}", text):
        if word in _STOPWORDS or word in consumed or word in month_words or word.isdigit():
            continue
        term = re.sub(r"[^a-z0-9]", "", word)
        if not df["search"].str.contains(term, regex=False).any():
            if len(term) < 5:
                continue
            # Typos and bank abbreviations: the closest word in any description.
            if description_words is None:
                description_words = {re.sub(r"[^a-z0-9]", "", w) for w in " ".join(df["description"]).lower().split()}
            best = process.extractOne(term, description_words, scorer=fuzz.ratio, score_cutoff=85)
            if not best:
                continue
            term = best[0]
        if term not in found.terms:
            found.terms.append(term)

    is_out, is_in = bool(_OUT_WORDS.search(text)), bool(_IN_WORDS.search(text))
    found.direction = "out" if is_out and not is_in else "in" if is_in and not is_out else ""
    if match := _MIN_AMOUNT_RE.search(text):
        found.min_amount = float(match[1].replace(",", ""))
    if match := _MAX_AMOUNT_RE.search(text):
        found.max_amount = float(match[1].replace(",", ""))
    found.largest = bool(_LARGEST_WORDS.search(text))
    return found


def apply_filter(df: pd.DataFrame, found: QuestionFilter) -> pd.DataFrame:
    mask = pd.Series(True, index=df.index)
    if found.start:
        mask &= df["date"] >= pd.Timestamp(found.start)
    if found.end:
        mask &= df["date"] <= pd.Timestamp(found.end)
    if found.categories:
        mask &= df["category"].isin(found.categories)
    if not any(c.lower() in TRANSFER_CATEGORIES for c in found.categories) and not found.terms:
        # "How much did I spend in May" shouldn't count paying off the card.
        mask &= ~df["transfer"]
    if found.terms:
        mask &= df["search"].apply(lambda s: any(term in s for term in found.terms))
    if found.direction == "out":
        mask &= df["amount"] < 0
    elif found.direction == "in":
        mask &= df["amount"] > 0
    if found.min_amount is not None:
        mask &= df["amount"].abs() >= found.min_amount
    if found.max_amount is not None:
        mask &= df["amount"].abs() <= found.max_amount
    return df[mask]


def _row(row) -> str:
    when = f"{row.date:%Y-%m-%d}" + (f" {row.time:%H:%M}" if pd.notna(row.time) and row.time else "")
    category = row.category + ("*" if row.guessed else "")
    return f"{when} | {row.description} | {money(row.amount)} | {category} | {row.account}"


def _rows_table(rows: pd.DataFrame) -> str:
    return "Date | Description | Amount | Category | Account\n" + "\n".join(_row(r) for _, r in rows.iterrows())


def _matching_section(df: pd.DataFrame, found: QuestionFilter, include_rows: bool) -> str:
    matched = apply_filter(df, found)
    header = f"Transactions matching the question ({found.describe()})"
    if matched.empty:
        return f"{header}: none. The user has no transactions matching these filters."

    spent = -matched.loc[matched["amount"] < 0, "amount"].sum()
    received = matched.loc[matched["amount"] > 0, "amount"].sum()
    lines = [
        f"{header}: {len(matched)} transaction(s), total spent {money(spent)}, total received {money(received)}, "
        f"net {money(received - spent)}."
    ]
    if matched["month"].nunique() > 1:
        per_month = matched.groupby("month")["amount"].sum()
        lines.append("By month (net): " + "; ".join(f"{m}: {money(v)}" for m, v in per_month.items()))
    if len(found.categories) != 1 and matched["category"].nunique() > 1:
        per_category = matched[matched["amount"] < 0].groupby("category")["amount"].sum().sort_values()
        if not per_category.empty:
            lines.append("Spent by category: " + "; ".join(f"{c}: {money(-v)}" for c, v in per_category.items()))

    if include_rows:
        shown = matched
        if found.largest or len(matched) > MAX_MATCHING_ROWS:
            shown = matched.reindex(matched["amount"].abs().sort_values(ascending=False).index).head(MAX_MATCHING_ROWS)
            if len(matched) > MAX_MATCHING_ROWS:
                lines.append(f"Showing the {MAX_MATCHING_ROWS} largest of {len(matched)}:")
        lines.append(_rows_table(shown))
    return "\n".join(lines)


def finance_sections(user, question: str = "", previous_question: str = "", today: date | None = None):
    """The finance context in two parts: what is the same for every question
    (totals, and every row for small histories) and what depends on this
    question. The model reads them in that order, so Ollama can reuse the
    already-processed first part from the user's previous question."""
    df = load_transactions(user)
    if df.empty:
        return "The user has not imported or entered any transactions yet.", ""
    today = today or date.today()

    full_dump = len(df) <= settings.ASSISTANT_FULL_DATA_ROWS
    stable = [overview(df)]
    if full_dump:
        stable.append(f"All {len(df)} transactions:\n" + _rows_table(df))

    found = parse_question(question, df, today)
    if previous_question and found.start is None and not found.terms:
        # A follow-up ("and dining?") keeps the previous question's period.
        found.start, found.end, found.period = parse_period(normalize_text(previous_question), today)

    if not found.is_empty:
        # With every row already included above, list only the totals here.
        specific = _matching_section(df, found, include_rows=not full_dump)
    elif not full_dump:
        specific = f"Most recent {RECENT_ROWS} transactions:\n" + _rows_table(df.tail(RECENT_ROWS))
    else:
        specific = ""
    return "\n\n".join(stable), specific


def build_finance_context(user, question: str, previous_question: str = "", today: date | None = None) -> str:
    """Everything the assistant needs to answer a question about the user's
    own money from their imported data."""
    return "\n\n".join(part for part in finance_sections(user, question, previous_question, today) if part)
