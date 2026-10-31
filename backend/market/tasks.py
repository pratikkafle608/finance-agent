import logging

from celery import shared_task

from .models import Symbol
from .services.ingest import SummariesDeferred, ingest_symbol, summarize_pending_news

logger = logging.getLogger(__name__)

# How long summaries wait before checking again whether the chat is done.
CHAT_DEFER_SECONDS = 30


def enqueue(task, *args) -> bool:
    """Queues a background task from a web request. Background refreshes are
    best-effort, so a broker outage (Redis down) is logged rather than
    turning an otherwise successful request into a 500.
    """
    try:
        # No publish retries: Celery's default retry/backoff holds the
        # request open for well over a minute when the broker is down.
        task.apply_async(args=args, retry=False)
    except Exception:
        logger.warning("could not queue %s; is the Celery broker up?", task.name, exc_info=True)
        return False
    return True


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
    try:
        return summarize_pending_news(limit=limit)
    except SummariesDeferred as deferred:
        # Try again shortly rather than waiting for the 10-minute schedule.
        summarize_news_task.apply_async(kwargs={"limit": limit}, countdown=CHAT_DEFER_SECONDS)
        return deferred.summarized
