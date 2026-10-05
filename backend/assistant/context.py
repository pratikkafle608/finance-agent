import logging
from datetime import date, timedelta

from django.db.models import Sum
from django.utils import timezone

from accounts.models import Account
from budget.models import Budget, Goal, Transaction
from market.models import Symbol
from market.services.ingest import get_or_create_symbol, ingest_symbol, refresh_quote
from market.tasks import enqueue, summarize_news_task

from .intent import (
    ACCOUNT_BALANCE,
    BUDGET_STATUS,
    FINANCIAL_ADVICE,
    MARKET,
    SPENDING_SUMMARY,
    TRANSACTION_SEARCH,
)

logger = logging.getLogger(__name__)

QUOTE_MAX_AGE = timedelta(minutes=15)
HEADLINES_PER_SYMBOL = 3


def _current_month_start() -> date:
    return date.today().replace(day=1)


def _account_balances(user) -> str:
    accounts = list(Account.objects.filter(owner=user, is_active=True))
    if not accounts:
        return "The user has no accounts on file."
    lines = [f"- {a.name} ({a.get_account_type_display()}): {a.current_balance} {a.currency}" for a in accounts]
    return "Account balances:\n" + "\n".join(lines)


def _spending_by_category(user, start: date) -> str:
    totals = (
        Transaction.objects.filter(account__owner=user, date__gte=start, amount__lt=0)
        .values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("total")
    )
    if not totals:
        return f"The user has no expense transactions recorded since {start.isoformat()}."
    lines = [f"- {row['category__name'] or 'Uncategorized'}: {abs(row['total'])}" for row in totals]
    return f"Spending by category since {start.isoformat()}:\n" + "\n".join(lines)


def _budget_status(user, start: date) -> str:
    budgets = Budget.objects.filter(owner=user, month=start).select_related("category")
    if not budgets:
        return f"The user has no budgets set for {start.isoformat()}."
    lines = []
    for budget in budgets:
        spent = abs(
            Transaction.objects.filter(
                account__owner=user, category=budget.category, date__gte=start, amount__lt=0
            ).aggregate(total=Sum("amount"))["total"]
            or 0
        )
        flag = " (OVER BUDGET)" if spent > budget.amount else ""
        lines.append(f"- {budget.category.name}: budgeted {budget.amount}, spent {spent}{flag}")
    return f"Budget status for {start.isoformat()}:\n" + "\n".join(lines)


def _cash_flow(user, start: date) -> str:
    month = Transaction.objects.filter(account__owner=user, date__gte=start)
    income = month.filter(amount__gt=0).aggregate(total=Sum("amount"))["total"] or 0
    expenses = abs(month.filter(amount__lt=0).aggregate(total=Sum("amount"))["total"] or 0)
    return (
        f"Cash flow since {start.isoformat()}: income {income}, expenses {expenses}, "
        f"net {income - expenses}"
    )


def _savings_goals(user) -> str:
    goals = list(Goal.objects.filter(owner=user))
    if not goals:
        return "The user has no savings goals set."
    lines = []
    for goal in goals:
        remaining = max(goal.target_amount - goal.saved_amount, 0)
        deadline = f", target date {goal.target_date.isoformat()}" if goal.target_date else ""
        lines.append(
            f"- {goal.name}: saved {goal.saved_amount} of {goal.target_amount} (remaining {remaining}{deadline})"
        )
    return "Savings goals:\n" + "\n".join(lines)


def _financial_profile(user) -> str:
    """Everything a tailored answer needs about the user's own money."""
    start = _current_month_start()
    return "\n\n".join(
        [
            _account_balances(user),
            _cash_flow(user, start),
            _spending_by_category(user, start),
            _budget_status(user, start),
            _savings_goals(user),
        ]
    )


def _resolve_symbols(user, tickers) -> list[Symbol]:
    """Symbols for the tickers named in the question plus the user's
    watchlist, creating unknown-but-valid tickers on the fly and refreshing
    any quote older than QUOTE_MAX_AGE so prices aren't stale.
    """
    symbols = []
    for ticker in tickers:
        if user is None:
            # Chat allows anonymous use, so only signed-in users may trigger
            # Yahoo lookups, new Symbol rows and summarization jobs.
            symbol = Symbol.objects.filter(ticker=ticker).first()
            if symbol is not None:
                symbols.append(symbol)
            continue
        try:
            symbol = get_or_create_symbol(ticker)
        except Exception:
            logger.warning("symbol lookup failed for %s", ticker, exc_info=True)
            symbol = None
        if symbol is None:
            continue
        if not symbol.news_items.exists():
            # First time this ticker is asked about: pull quote + raw headlines
            # now, and summarize them in the background for next time.
            try:
                if ingest_symbol(symbol)["news_created"]:
                    enqueue(summarize_news_task)
            except Exception:
                logger.warning("live ingest failed for %s", ticker, exc_info=True)
        symbols.append(symbol)
    if user is not None:
        symbols += [item.symbol for item in user.watchlist_items.select_related("symbol")]
    symbols = list({symbol.id: symbol for symbol in symbols}.values())

    stale_before = timezone.now() - QUOTE_MAX_AGE
    for symbol in symbols:
        if symbol.last_quote_at is None or symbol.last_quote_at < stale_before:
            try:
                refresh_quote(symbol)
            except Exception:
                logger.warning("quote refresh failed for %s", symbol.ticker, exc_info=True)
    return symbols


def _market_snapshot(user, tickers) -> str:
    symbols = _resolve_symbols(user, tickers)
    if not symbols:
        return "No market data: the user has no watchlist and named no recognised tickers."

    blocks = []
    for symbol in symbols:
        if symbol.last_price is None:
            price = "price unavailable"
        else:
            # Spelled out: the small model tends to drop a leading minus sign.
            pct = symbol.last_price_change_percent
            change = f", {'up' if pct >= 0 else 'down'} {abs(pct):.2f}% today" if pct is not None else ""
            price = f"{symbol.last_price:.2f} {symbol.currency}{change}"
        lines = [f"- {symbol.ticker} ({symbol.name or symbol.get_asset_type_display()}): {price}"]
        for news in symbol.news_items.all()[:HEADLINES_PER_SYMBOL]:
            when = f"{news.published_at:%Y-%m-%d} " if news.published_at else ""
            lines.append(f"    news {when}- {news.summary or news.title}")
        blocks.append("\n".join(lines))
    return "Market data (quotes and recent headlines):\n" + "\n".join(blocks)


def build_context(user, intent: str, tickers=()) -> str:
    """Pulls a concise, grounded snapshot of the user's own data (and market
    data where relevant) for the given intent, so the model answers from
    real records instead of guessing. Returns "" when there is nothing
    relevant to ground on, leaving the raw message as-is.
    """
    if intent == MARKET:
        sections = [_market_snapshot(user, tickers)]
        if user is not None:
            # Enough of the user's position to relate market moves to them.
            start = _current_month_start()
            sections += [_account_balances(user), _cash_flow(user, start)]
        return "\n\n".join(sections)

    if user is None:
        return ""

    if intent == FINANCIAL_ADVICE:
        return _financial_profile(user) + "\n\n" + _market_snapshot(user, tickers)

    if intent == ACCOUNT_BALANCE:
        return _account_balances(user)

    if intent == SPENDING_SUMMARY:
        return _spending_by_category(user, _current_month_start())

    if intent == BUDGET_STATUS:
        return _budget_status(user, _current_month_start())

    if intent == TRANSACTION_SEARCH:
        recent = Transaction.objects.filter(account__owner=user).select_related("category")[:10]
        if not recent:
            return "The user has no transactions on file."
        lines = [
            f"- {t.date.isoformat()} | {t.description} | {t.amount} | "
            f"{t.category.name if t.category else 'Uncategorized'}"
            for t in recent
        ]
        return "Most recent transactions:\n" + "\n".join(lines)

    return ""
