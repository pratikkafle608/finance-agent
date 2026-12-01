import logging
from datetime import date, timedelta

from django.db.models import Sum
from django.utils import timezone

from accounts.models import Account
from budget.models import Budget, Goal, Transaction
from filings.services.lookup import filings_section
from market.models import Symbol
from market.services.analysis import analysis_flags, analyze_ticker, describe_analysis
from market.services.ingest import get_or_create_symbol, ingest_symbol, refresh_quote
from market.tasks import enqueue, summarize_news_task

from .finance_data import finance_sections
from .intent import FINANCIAL_ADVICE, MARKET, SEC_FILINGS

logger = logging.getLogger(__name__)

QUOTE_MAX_AGE = timedelta(minutes=15)
HEADLINES_PER_SYMBOL = 3
# Each analysis is up to three Yahoo downloads when not cached.
MAX_ANALYZED_SYMBOLS = 3


def _current_month_start() -> date:
    return date.today().replace(day=1)


def _account_balances(user) -> str:
    accounts = list(Account.objects.filter(owner=user, is_active=True))
    if not accounts:
        return "The user has no accounts on file."
    lines = [f"- {a.name} ({a.get_account_type_display()}): {a.current_balance} {a.currency}" for a in accounts]
    return "Account balances:\n" + "\n".join(lines)


def _budget_status(user) -> str:
    """Budgets for the current month, or the latest month that has any."""
    latest = Budget.objects.filter(owner=user, month__lte=date.today()).order_by("-month").first()
    month = latest.month if latest else _current_month_start()
    budgets = Budget.objects.filter(owner=user, month=month).select_related("category")
    if not budgets:
        return "The user has no budgets set."
    next_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    lines = []
    for budget in budgets:
        spent = abs(
            Transaction.objects.filter(
                account__owner=user, category=budget.category, date__gte=month, date__lt=next_month, amount__lt=0
            ).aggregate(total=Sum("amount"))["total"]
            or 0
        )
        flag = " (OVER BUDGET)" if spent > budget.amount else ""
        lines.append(f"- {budget.category.name}: budgeted {budget.amount}, spent {spent}{flag}")
    return f"Budget status for {month:%B %Y}:\n" + "\n".join(lines)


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


def stock_analyses(user, intent: str, tickers=()) -> list[dict]:
    """Risk/return and indicator analysis for the stocks a question is about:
    the tickers it names or, for a market question naming none, the start of
    the watchlist. Each is {ticker, name, facts, flags}: facts are the exact
    sentences from describe_analysis, flags its verdicts. Anonymous users only get analyses
    already cached, so they can't trigger Yahoo downloads."""
    if tickers:
        symbols = []
        for ticker in tickers:
            try:
                if user is None:
                    symbol = Symbol.objects.filter(ticker=ticker).first()
                else:
                    symbol = get_or_create_symbol(ticker)
            except Exception:
                logger.warning("symbol lookup failed for %s", ticker, exc_info=True)
                symbol = None
            if symbol is not None:
                symbols.append(symbol)
    elif intent == MARKET and user is not None:
        symbols = [item.symbol for item in user.watchlist_items.select_related("symbol")]
    else:
        symbols = []

    analyses = []
    for symbol in symbols[:MAX_ANALYZED_SYMBOLS]:
        try:
            result = analyze_ticker(symbol.ticker, fetch=user is not None)
        except Exception:
            logger.warning("analysis failed for %s", symbol.ticker, exc_info=True)
            result = None
        if result is not None:
            analyses.append(
                {
                    "ticker": symbol.ticker,
                    "name": symbol.name or symbol.ticker,
                    "facts": describe_analysis(result, symbol.currency or "USD"),
                    "flags": analysis_flags(result),
                }
            )
    return analyses


def analysis_section(analyses) -> str:
    blocks = [f"{a['ticker']} ({a['name']}):\n" + "\n".join(f"- {fact}" for fact in a["facts"]) for a in analyses]
    return (
        "Stock analysis (computed by the pandas and ta libraries from daily prices; "
        "these figures and readings are exact - copy them, don't recalculate):\n" + "\n".join(blocks)
    )


def _stable_sections(user, finance_stable: str) -> str:
    return "\n\n".join([_account_balances(user), finance_stable, _budget_status(user), _savings_goals(user)])


def stable_context(user) -> str:
    """The opening of every signed-in finance question's context: the same
    whatever is asked, until the user's data changes."""
    return _stable_sections(user, finance_sections(user)[0])


def build_context(
    user, intent: str, tickers=(), question: str = "", previous_question: str = "", analyses=(), filings=()
) -> str:
    """A grounded snapshot for the model to answer from. Signed-in users'
    questions always get their own data - totals over every imported
    transaction, the rows the question is about (or all of them), balances,
    budgets and goals - whatever the intent, so any question about their
    money is answered from their records. Market data is added for market
    and advice questions; a market question with stock analysis gets just
    balances, quotes and the analysis. A question about SEC filings gets
    just the parsed filings; any other question naming a tracked filer gets
    them added. Anonymous users only get public market data and filings.
    """
    if intent == SEC_FILINGS:
        # The filings alone: the small model answers best from a short prompt.
        return filings_section(filings)

    if user is None:
        sections = [_market_snapshot(None, tickers)] if intent == MARKET else []
        if analyses:
            sections.append(analysis_section(analyses))
        if filings:
            sections.append(filings_section(filings))
        return "\n\n".join(sections)

    if intent == MARKET and analyses:
        # A question about a stock itself: the transaction history would only
        # crowd the analysis for the small model. Advice questions keep it.
        return "\n\n".join([_account_balances(user), _market_snapshot(user, tickers), analysis_section(analyses)])

    stable, specific = finance_sections(user, question, previous_question)
    # What every question shares comes first and the rows this question is
    # about last, so consecutive questions start with the same text and
    # Ollama reuses the part it has already read (see stable_context).
    sections = [_stable_sections(user, stable)]
    if specific:
        sections.append(specific)
    if intent in (MARKET, FINANCIAL_ADVICE) or tickers:
        sections.append(_market_snapshot(user, tickers))
    if analyses:
        sections.append(analysis_section(analyses))
    if filings:
        sections.append(filings_section(filings))
    return "\n\n".join(sections)
