"""Reads SEC EDGAR for Form 4 (insider trades) and Schedule 13D (5%+
ownership) filings.

Two libraries split the work:
- py-sec-edgar reads SEC's live "current filings" feed, which lists a
  filing within minutes of the SEC accepting it, so new filings are
  spotted quickly.
- edgartools fetches a filer's filing history (to backfill and to catch
  anything the feed missed) and parses each filing into structured data,
  which is turned here into short factual sentences the assistant quotes.

The SEC refuses requests without a contact in the User-Agent, so nothing
runs until SEC_EDGAR_IDENTITY is set.
"""

import itertools
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)

FORM_4 = ("4", "4/A")
# SEC renamed the 13D forms when they became structured XML (Dec 2024);
# older filings still carry the "SC" names.
SCHEDULE_13D = ("SCHEDULE 13D", "SCHEDULE 13D/A", "SC 13D", "SC 13D/A")
TRACKED_FORMS = FORM_4 + SCHEDULE_13D

# In the live feed each filing is listed once per party, tagged with that
# party's role. Only these roles mean the tracked CIK made the filing (a
# fund *about* which someone else filed shows up as "Subject"/"Issuer").
FILER_ROLES = {"Reporting", "Filed by"}

FEED_COUNT = 100
MAX_TRANSACTIONS = 6
MAX_PERSONS = 4
PURPOSE_CHARS = 320

_ROLE = re.compile(r"\((\d{10})\)\s*\(([^)]+)\)")
_ACCESSION_IN_URL = re.compile(r"(\d{10}-\d{2}-\d{6})-index")
_ACCESSION_IN_SUMMARY = re.compile(r"AccNo:\s*(?:</b>)?\s*(\d{10}-\d{2}-\d{6})")
_FILED_IN_SUMMARY = re.compile(r"Filed:\s*(?:</b>)?\s*(\d{4}-\d{2}-\d{2})")
_SPACES = re.compile(r"\s+")
# "Common Stock, $0.01 par value per share" -> "Common Stock": the par value
# is a legal detail, and one more number for the small model to misquote.
_PAR_VALUE = re.compile(r",?\s*(\$?\d*\.?\d+\s+)?par value.*$", re.IGNORECASE)


class SecNotConfigured(RuntimeError):
    pass


@dataclass
class FoundFiling:
    """A filing spotted in the feed or a filer's history, not yet parsed."""

    accession_no: str
    form: str
    filed_on: date | None
    filer_cik: str  # who it was found under; blank when found under the issuer
    filer_name: str
    url: str


@dataclass
class ParsedFiling:
    issuer_name: str = ""
    issuer_cik: str = ""
    issuer_ticker: str = ""
    filer_names: list[str] = field(default_factory=list)
    filer_ciks: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)


def pad_cik(cik) -> str:
    digits = re.sub(r"\D", "", str(cik))
    if not digits:
        raise ValueError(f"not a CIK: {cik!r}")
    return digits.zfill(10)


def identity() -> str:
    value = (settings.SEC_EDGAR_IDENTITY or "").strip()
    if not value:
        raise SecNotConfigured(
            "Set SEC_EDGAR_IDENTITY to a name and contact email (e.g. 'Selfonomics you@example.com'); "
            "the SEC refuses requests without one."
        )
    return value


def filing_url(cik: str, accession_no: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession_no.replace('-', '')}/{accession_no}-index.htm"


# --- edgartools -----------------------------------------------------------

_edgar_lock = threading.Lock()
_edgar_identity = None


def _edgar():
    """edgartools with the SEC identity set. edgar.entity is imported up
    front: in edgartools 6.2, Filing.obj() otherwise fails on a circular
    import (edgar.funds <-> edgar.entity) in a fresh process."""
    global _edgar_identity
    import edgar
    import edgar.entity  # noqa: F401

    wanted = identity()
    with _edgar_lock:
        if _edgar_identity != wanted:
            edgar.set_identity(wanted)
            _edgar_identity = wanted
    return edgar


def filer_history(cik: str, limit: int = 15, since: date | None = None) -> list[FoundFiling]:
    """The CIK's most recent Form 4 / 13D filings from its EDGAR history.
    For a company this includes filings *about* it (its insiders' Form 4s),
    so callers check the parsed filer list before treating one as theirs."""
    entity = _edgar().Entity(int(cik))
    found = []
    for filing in itertools.islice(entity.get_filings(form=list(TRACKED_FORMS)), limit):
        filed_on = _as_date(filing.filing_date)
        if since and filed_on and filed_on < since:
            break  # newest first
        found.append(
            FoundFiling(
                accession_no=filing.accession_no,
                form=filing.form,
                filed_on=filed_on,
                filer_cik=pad_cik(cik),
                filer_name=entity.name or "",
                url=filing_url(cik, filing.accession_no),
            )
        )
    return found


def issuer_history(ticker: str, limit: int = 4) -> list[FoundFiling]:
    """The latest Form 4 / 13D filings about a company (by its insiders and
    big holders), newest first."""
    company = _edgar().Company(ticker)
    found = []
    for filing in itertools.islice(company.get_filings(form=list(TRACKED_FORMS)), limit):
        found.append(
            FoundFiling(
                accession_no=filing.accession_no,
                form=filing.form,
                filed_on=_as_date(filing.filing_date),
                filer_cik="",  # filed about the company, by someone the parse names
                filer_name="",
                url=filing_url(company.cik, filing.accession_no),
            )
        )
    return found


def parse_filing(accession_no: str) -> ParsedFiling:
    filing = _edgar().get_by_accession_number(accession_no)
    if filing is None:
        raise LookupError(f"EDGAR has no filing {accession_no}")
    doc = filing.obj()
    filed_on = _as_date(filing.filing_date)
    if filing.form in FORM_4:
        return form4_facts(doc, filing.form, filed_on)
    if filing.form in SCHEDULE_13D:
        return schedule13d_facts(doc, filing.form, filed_on)
    raise ValueError(f"{accession_no} is a {filing.form}, not a Form 4 or Schedule 13D")


def _as_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number  # NaN


def _shares(value) -> str:
    return f"{abs(_int(value) or 0):,}"


def _security(title) -> str:
    return _PAR_VALUE.sub("", str(title or "")).strip()


def _dollars(value) -> str:
    number = abs(_num(value) or 0)
    return f"${number:,.2f}" if number < 1000 else f"${number:,.0f}"


def form4_facts(doc, form: str, filed_on: date | None) -> ParsedFiling:
    """Facts from an edgartools Form4: who traded, what, how many shares, at
    what price, and what they hold afterwards. Built from the structured
    transactions rather than Form4.to_context(), which labels derivative
    rows (warrants, notes) as common-stock purchases."""
    summary = doc.get_ownership_summary()
    owners = list(getattr(doc.reporting_owners, "owners", None) or [])
    issuer = doc.issuer
    parsed = ParsedFiling(
        issuer_name=getattr(issuer, "name", "") or "",
        issuer_cik=pad_cik(issuer.cik) if getattr(issuer, "cik", None) else "",
        issuer_ticker=(getattr(issuer, "ticker", "") or "").upper(),
        filer_names=[o.name for o in owners if getattr(o, "name", None)] or [summary.insider_name],
        filer_ciks=[pad_cik(o.cik) for o in owners if getattr(o, "cik", None)],
    )
    who = " / ".join(parsed.filer_names)
    role = f" ({summary.position})" if getattr(summary, "position", "") else ""
    company = parsed.issuer_name + (f" ({parsed.issuer_ticker})" if parsed.issuer_ticker else "")
    when = f" on {filed_on.isoformat()}" if filed_on else ""
    traded = f", for trades dated {summary.reporting_date}" if getattr(summary, "reporting_date", None) else ""
    facts = [f"{who}{role} filed a Form {form}{when} about {company}{traded}."]

    transactions = list(summary.transactions or [])
    for t in transactions[:MAX_TRANSACTIONS]:
        kind = t.code_description or t.display_name or t.transaction_type or "Transaction"
        security = _security(t.security_title) or "shares"
        if getattr(t, "is_derivative", False) or t.security_type == "derivative":
            facts.append(f"Derivative {kind.lower()}: {_shares(t.shares)} of {security}.")
            continue
        price = _num(t.price_per_share)
        value = _num(t.value)
        line = f"{kind}: {_shares(t.shares)} shares of {security}"
        if price:
            line += f" at {_dollars(price)} per share"
        if value:
            line += f" ({_dollars(value)} in total)"
        facts.append(line + ".")
    if len(transactions) > MAX_TRANSACTIONS:
        facts.append(f"Plus {len(transactions) - MAX_TRANSACTIONS} more transactions in the filing.")

    net = _int(summary.net_change)
    if net:
        direction = "bought" if net > 0 else "sold"
        worth = f" worth {_dollars(summary.net_value)}" if _num(summary.net_value) else ""
        facts.append(f"Net: {direction} {_shares(net)} shares{worth}.")
    remaining = _int(summary.remaining_shares)
    if remaining is not None:
        facts.append(f"Shares held after these trades: {remaining:,}.")
    if getattr(summary, "has_10b5_1_plan", False):
        facts.append("The trades were made under a pre-arranged Rule 10b5-1 trading plan.")
    parsed.facts = facts
    return parsed


def schedule13d_facts(doc, form: str, filed_on: date | None) -> ParsedFiling:
    """Facts from an edgartools Schedule13D: who owns how much of which
    company, and (when the filing states it) why."""
    issuer = doc.issuer_info
    persons = list(doc.reporting_persons or [])
    parsed = ParsedFiling(
        issuer_name=getattr(issuer, "name", "") or "",
        issuer_cik=pad_cik(issuer.cik) if getattr(issuer, "cik", None) else "",
        filer_names=[p.name for p in persons if getattr(p, "name", None)],
        filer_ciks=[pad_cik(p.cik) for p in persons if getattr(p, "cik", None)],
    )
    if parsed.issuer_cik:
        try:
            from edgar.reference.tickers import find_ticker

            parsed.issuer_ticker = (find_ticker(parsed.issuer_cik) or "").upper()
        except Exception:
            logger.debug("no ticker for CIK %s", parsed.issuer_cik, exc_info=True)

    who = " / ".join(parsed.filer_names) or "The filers"
    company = parsed.issuer_name + (f" ({parsed.issuer_ticker})" if parsed.issuer_ticker else "")
    amendment = ""
    if getattr(doc, "is_amendment", False):
        number = getattr(doc, "amendment_number", None)
        amendment = f" (amendment no. {number})" if number else " (an amendment)"
    when = f" on {filed_on.isoformat()}" if filed_on else ""
    facts = [f"{who} filed a {form}{amendment}{when} about {company}."]
    event = getattr(doc, "date_of_event", None)
    if event:
        facts.append(f"Date of the event that required the filing: {event}.")

    percent = _num(doc.total_percent)
    shares = _int(doc.total_shares)
    security = _security(getattr(getattr(doc, "security_info", None), "title", "")) or "the class"
    if shares is not None and percent is not None:
        facts.append(f"They report beneficially owning {shares:,} shares, {percent:g}% of {security}.")
    if len(persons) > 1:
        for p in persons[:MAX_PERSONS]:
            p_shares, p_percent = _int(p.aggregate_amount), _num(p.percent_of_class)
            if p_shares is not None and p_percent is not None:
                facts.append(f"{p.name}: {p_shares:,} shares ({p_percent:g}%).")

    items = getattr(doc, "items", None)
    purpose = getattr(items, "item4_purpose_of_transaction", None) if items else None
    if purpose:
        text = _SPACES.sub(" ", str(purpose)).strip()
        if len(text) > PURPOSE_CHARS:
            text = text[:PURPOSE_CHARS].rsplit(" ", 1)[0] + "…"
        facts.append(f"Purpose of the transaction (Item 4, excerpt): {text}")
    parsed.facts = facts
    return parsed


# --- py-sec-edgar ---------------------------------------------------------

_feed_lock = threading.Lock()


def _feed():
    """py-sec-edgar's live feed reader. Importing py-sec-edgar reconfigures
    the root logger: it clears the existing handlers (Celery's) and adds an
    INFO stdout handler and a log file. The root logger is put back exactly
    as it was: Django and Celery own logging here."""
    agent = identity()
    with _feed_lock:
        os.environ["SEC_USER_AGENT"] = agent  # read once, when py-sec-edgar's settings load
        root = logging.getLogger()
        handlers, level = list(root.handlers), root.level
        try:
            from py_sec_edgar.feeds.rss import RecentFilingsFeed
            from py_sec_edgar.settings import settings as pse_settings
        finally:
            for handler in root.handlers:
                if handler not in handlers:
                    handler.close()
            root.handlers[:] = handlers
            root.setLevel(level)
        pse_settings.user_agent = agent
    return RecentFilingsFeed()


def parse_feed_entry(entry: dict, cik: str) -> FoundFiling | None:
    """A FoundFiling for one live-feed entry, or None unless it's a Form 4 /
    13D that `cik` filed (rather than one filed about it)."""
    form = (entry.get("form_type") or "").strip().upper()
    if form not in TRACKED_FORMS:
        return None
    title = entry.get("raw_title") or entry.get("filing_name") or ""
    role = _ROLE.search(title)
    if not role or role.group(1) != cik or role.group(2).strip() not in FILER_ROLES:
        return None
    url = entry.get("filing_url") or entry.get("raw_link") or ""
    summary = entry.get("raw_summary") or entry.get("description") or ""
    accession = _ACCESSION_IN_URL.search(url) or _ACCESSION_IN_SUMMARY.search(summary)
    if not accession:
        return None
    filed = _FILED_IN_SUMMARY.search(summary)
    return FoundFiling(
        accession_no=accession.group(1),
        form=form,
        filed_on=_as_date(filed.group(1)) if filed else None,
        filer_cik=cik,
        filer_name=(entry.get("company_name") or "").strip(),
        url=url or filing_url(cik, accession.group(1)),
    )


def live_filings(cik: str) -> list[FoundFiling]:
    """Form 4 / 13D filings `cik` made in the last few business days, from
    SEC's current-filings feed. py-sec-edgar logs and returns nothing when
    the feed can't be read, so a miss here is caught later by the catch-up
    over the filer's history."""
    entries = _feed().fetch_recent_filings(count=FEED_COUNT, cik=cik)
    found = [parse_feed_entry(entry, cik) for entry in entries]
    return list({f.accession_no: f for f in found if f}.values())


# --- SEC entity search ------------------------------------------------------

ENTITY_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"


def search_entities(query: str, limit: int = 8) -> list[dict]:
    """People, funds and companies on EDGAR whose name matches `query`, as
    [{cik, name}]: the lookup behind EDGAR's own search box. edgartools'
    find_company only covers listed companies, not people like "Carl Icahn"."""
    response = httpx.get(
        ENTITY_SEARCH_URL,
        params={"keysTyped": query},
        headers={"User-Agent": identity()},
        timeout=10.0,
    )
    response.raise_for_status()
    hits = response.json().get("hits", {}).get("hits", [])
    return [{"cik": pad_cik(hit["_id"]), "name": hit["_source"]["entity"]} for hit in hits[:limit]]
