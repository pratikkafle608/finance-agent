import logging

from celery import shared_task

from .models import Symbol
from .services.ingest import ingest_symbol, summarize_pending_news

logger = logging.getLogger(__name__)


@shared_task
def refresh_symbol(symbol_id: int) -> dict:
    symbol = Symbol.objects.get(id=symbol_id)
    result = ingest_symbol(symbol)
    if result["news_created"]:
        summarize_news_task.delay()
    return {"ticker": symbol.ticker, "news_created": result["news_created"]}


@shared_task
def refresh_watchlist_symbols() -> int:
    """Refreshes price + news for every Symbol at least one user watches."""
    symbols = Symbol.objects.filter(watchlist_items__isnull=False).distinct()
    news_created = 0
    for symbol in symbols:
        try:
            news_created += ingest_symbol(symbol)["news_created"]
        except Exception:
            # One bad ticker or a Yahoo hiccup shouldn't stop the others.
            logger.warning("market refresh failed for %s", symbol.ticker, exc_info=True)
    if news_created:
        summarize_news_task.delay()
    return news_created


@shared_task
def summarize_news_task(limit: int = 10) -> int:
    return summarize_pending_news(limit=limit)
