import logging
from datetime import date, timedelta

from celery import shared_task

from .models import Filing, TrackedFiler
from .services import sec
from .services.record import MAX_PARSE_ATTEMPTS, parse_into, record

logger = logging.getLogger(__name__)

CATCH_UP_DAYS = 7
BACKFILL_FILINGS = 5
RETRY_PARSE_BATCH = 5


def _tracked_ciks() -> list[str]:
    return list(TrackedFiler.objects.values_list("cik", flat=True).distinct())


@shared_task
def poll_tracked_filers() -> int:
    """Checks SEC's live feed for new Form 4 / 13D filings by every tracked
    CIK and alerts their trackers. Runs every FILINGS_POLL_SECONDS."""
    new = 0
    try:
        for cik in _tracked_ciks():
            try:
                found = sec.live_filings(cik)
            except sec.SecNotConfigured:
                raise
            except Exception:
                logger.warning("live feed check failed for CIK %s", cik, exc_info=True)
                continue
            for item in found:
                new += record(item, alert=True).created
        # Filings that failed to parse earlier (EDGAR can lag the feed).
        pending = Filing.objects.filter(parsed_at__isnull=True, parse_attempts__lt=MAX_PARSE_ATTEMPTS)
        for filing in pending.order_by("-detected_at")[:RETRY_PARSE_BATCH]:
            parse_into(filing)
    except sec.SecNotConfigured as exc:
        logger.warning("SEC filing alerts are off: %s", exc)
    return new


@shared_task
def catch_up_filings() -> int:
    """Rechecks each tracked CIK's EDGAR history for the last week, for
    filings the live feed missed (feed errors, the worker being down)."""
    since = date.today() - timedelta(days=CATCH_UP_DAYS)
    linked = 0
    try:
        for cik in _tracked_ciks():
            try:
                history = sec.filer_history(cik, since=since)
            except sec.SecNotConfigured:
                raise
            except Exception:
                logger.warning("EDGAR history check failed for CIK %s", cik, exc_info=True)
                continue
            for item in history:
                linked += record(item, alert=True, verify_filer=True).linked
    except sec.SecNotConfigured as exc:
        logger.warning("SEC filing alerts are off: %s", exc)
    return linked


@shared_task
def backfill_filer(cik: str) -> int:
    """Loads a newly tracked filer's latest filings, without alerting, so
    the Filings page and the assistant have them straight away."""
    linked = 0
    try:
        for item in sec.filer_history(cik):
            linked += record(item, alert=False, verify_filer=True).linked
            if linked >= BACKFILL_FILINGS:
                break
    except sec.SecNotConfigured as exc:
        logger.warning("SEC filing alerts are off: %s", exc)
    return linked
