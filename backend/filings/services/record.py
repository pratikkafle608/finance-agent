"""Stores filings found on EDGAR, parses them, and alerts the users who
track the filer."""

import logging
from datetime import timedelta
from typing import NamedTuple

from django.utils import timezone

from ..models import Filing, FilingAlert, TrackedFiler
from . import sec

logger = logging.getLogger(__name__)

MAX_PARSE_ATTEMPTS = 3


def parse_into(filing: Filing) -> bool:
    """Parses the filing with edgartools and saves its issuer, filers and
    facts. False (and one more attempt counted) when it can't be parsed."""
    if filing.parsed_at or filing.parse_attempts >= MAX_PARSE_ATTEMPTS:
        return bool(filing.parsed_at)
    try:
        parsed = sec.parse_filing(filing.accession_no)
    except sec.SecNotConfigured:
        raise
    except Exception:
        filing.parse_attempts += 1
        filing.save(update_fields=["parse_attempts"])
        logger.warning("could not parse filing %s", filing.accession_no, exc_info=True)
        return False
    filing.issuer_name = parsed.issuer_name[:200]
    filing.issuer_cik = parsed.issuer_cik
    filing.issuer_ticker = parsed.issuer_ticker[:20]
    if parsed.filer_names:
        filing.filer_name = " / ".join(parsed.filer_names)[:300]
    filing.filer_ciks = ",".join(dict.fromkeys(filing.cik_list + parsed.filer_ciks))[:300]
    filing.facts = parsed.facts
    filing.parsed_at = timezone.now()
    filing.save()
    return True


class Recorded(NamedTuple):
    filing: Filing
    created: bool  # first time this filing was seen
    linked: bool  # the filing is by found.filer_cik


def alert_trackers(filing: Filing, cik: str) -> int:
    """Alerts everyone tracking `cik`, except those who started tracking
    after the filing was made: it's history to them, not news (a day of
    slack for EDGAR dates being US Eastern)."""
    trackers = TrackedFiler.objects.filter(cik=cik)
    if filing.filed_on:
        trackers = trackers.filter(added_at__date__lte=filing.filed_on + timedelta(days=1))
    owner_ids = trackers.values_list("owner_id", flat=True)
    alerts = [FilingAlert(owner_id=owner_id, filing=filing) for owner_id in owner_ids]
    FilingAlert.objects.bulk_create(alerts, ignore_conflicts=True)
    return len(alerts)


def record(found: sec.FoundFiling, *, alert: bool, verify_filer: bool = False) -> Recorded:
    """Saves (and parses) a found filing, linking it to found.filer_cik.

    alert: notify everyone tracking that CIK if the filing is new to them.
    verify_filer: the filing came from a CIK's history, which for a company
    also lists filings *about* it; link it only if the parsed filing names
    the CIK as a filer."""
    filing, created = Filing.objects.get_or_create(
        accession_no=found.accession_no,
        defaults={
            "form": found.form,
            "filed_on": found.filed_on,
            "filer_name": found.filer_name[:300],
            "url": found.url,
        },
    )
    linked_before = set() if created else set(filing.cik_list)
    parse_into(filing)
    cik = found.filer_cik
    if verify_filer and filing.parsed_at and filing.cik_list and cik not in filing.cik_list:
        return Recorded(filing, created, False)
    if cik and cik not in filing.cik_list:
        filing.filer_ciks = ",".join(filing.cik_list + [cik])[:300]
        filing.save(update_fields=["filer_ciks"])
    if alert:
        # Everyone newly linked: the parse may name co-filers (the fund
        # behind a billionaire) that other users track.
        for newly_linked in [c for c in filing.cik_list if c not in linked_before]:
            alert_trackers(filing, newly_linked)
    return Recorded(filing, created, True)
