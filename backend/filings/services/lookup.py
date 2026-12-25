"""Finds the filings a chat question is about, for the assistant's context.

In order: filers the user tracks (or any stored filer) named in the
question, an explicit "CIK 921669", insider filings about tickers it names,
and, for a filings question naming none of those, a person or fund looked
up on EDGAR by name. A filings question that names nothing gets the user's
latest tracked filings. Only signed-in users trigger EDGAR requests;
anonymous chats see filings already stored.
"""

import logging
import re

from django.db.models import Q

from ..models import Filing, TrackedFiler
from . import sec
from .record import record

logger = logging.getLogger(__name__)

MAX_FILINGS = 5
PER_FILER = 3
RECENT_FILERS_SCANNED = 300
NAME_LOOKUP_CANDIDATES = 8

# Words in filer names too generic to identify anyone in a question.
_GENERIC = {
    "capital", "management", "partners", "partner", "fund", "funds", "holdings", "holding", "group", "trust",
    "investments", "investment", "advisors", "advisers", "associates", "company", "corp", "corporation",
    "limited", "global", "international", "enterprises", "equity", "asset", "assets", "financial", "family",
    "office", "foundation", "master", "offshore", "onshore", "opportunities", "value", "growth", "square",
}  # fmt: skip
# Capitalised words in a question that aren't a name.
_NOT_NAMES = {
    "what", "who", "when", "where", "why", "how", "which", "did", "does", "do", "has", "have", "had", "is",
    "are", "was", "were", "can", "could", "would", "should", "will", "show", "tell", "give", "list", "any",
    "the", "a", "an", "i", "my", "me", "sec", "edgar", "form", "forms", "schedule", "filing", "filings",
    "filed", "file", "insider", "insiders", "latest", "recent", "new", "last", "this", "today", "please",
    "billionaire", "fund", "hedge", "stake", "buy", "sell", "bought", "sold", "trades", "trade", "and", "or",
}  # fmt: skip
_CIK = re.compile(r"\bcik\s*#?\s*(\d{1,10})\b", re.IGNORECASE)
_NAME_PHRASE = re.compile(r"\b[A-Z][\w.'&-]*(?:\s+[A-Z][\w.'&-]*)*")


def name_keys(name: str) -> set[str]:
    """Distinctive words of a filer's name: "ICAHN CARL C" -> {icahn, carl}."""
    return {w for w in re.findall(r"[a-z]{4,}", name.lower()) if w not in _GENERIC}


def _mentions(question: str, name: str) -> bool:
    words = set(re.findall(r"[a-z]+", question.lower()))
    return bool(name_keys(name) & words)


def _parsed_first(filings) -> list[Filing]:
    unique = list({f.id: f for f in filings}.values())
    return sorted(unique, key=lambda f: f.parsed_at is None)[:MAX_FILINGS]


def _by_cik(cik: str, limit: int = PER_FILER) -> list[Filing]:
    return list(Filing.objects.filter(filer_ciks__contains=cik)[:limit])


def _name_phrase(question: str) -> str:
    """The first capitalised phrase that could be a person or fund."""
    for phrase in _NAME_PHRASE.findall(question):
        words = [w for w in phrase.split() if w.lower().strip(".'") not in _NOT_NAMES]
        # All-caps short words are tickers or acronyms (13D, SEC, NVDA).
        words = [w for w in words if not (w.isupper() and len(w) <= 5)]
        if words:
            return " ".join(words)
    return ""


def _look_up_filer(question: str) -> list[Filing]:
    """Filings by a person or fund named in the question, found by name on
    EDGAR and fetched with edgartools."""
    phrase = _name_phrase(question)
    if not phrase:
        return []
    hits = sec.search_entities(phrase) or sec.search_entities(phrase.split()[-1])
    return _filer_filings(hits[0]["cik"]) if hits else []


def _about_ticker(ticker: str, live: bool) -> list[Filing]:
    stored = list(Filing.objects.filter(issuer_ticker=ticker)[:PER_FILER])
    if stored or not live:
        return stored
    found = []
    for item in sec.issuer_history(ticker, limit=PER_FILER):
        filing = record(item, alert=False).filing
        if filing.issuer_ticker == ticker or not filing.issuer_ticker:
            found.append(filing)
    return found


def filings_for_question(user, question: str, tickers=(), filings_question: bool = False) -> list[Filing]:
    """The filings to show the model for this question. Without
    `filings_question` (an ordinary budget or stock question) only stored
    filings by a filer named in it are returned, with no EDGAR requests."""
    live = user is not None and filings_question
    results: list[Filing] = []

    if user is not None:
        for tracked in TrackedFiler.objects.filter(owner=user):
            if _mentions(question, tracked.name):
                results += _by_cik(tracked.cik)
    if not results:
        recent = Filing.objects.order_by("-detected_at")[:RECENT_FILERS_SCANNED]
        results += [f for f in recent if f.filer_name and _mentions(question, f.filer_name)][:MAX_FILINGS]
    for match in _CIK.finditer(question):
        cik = sec.pad_cik(match.group(1))
        results += _by_cik(cik)
        if live and not _by_cik(cik, 1):
            results += _safe(lambda: _filer_filings(cik), "EDGAR lookup failed for CIK %s", cik)

    if not filings_question:
        return _parsed_first(results)

    for ticker in tickers:
        results += _safe(lambda: _about_ticker(ticker, live), "insider filings lookup failed for %s", ticker)
    if not results and live:
        results += _safe(lambda: _look_up_filer(question), "EDGAR name lookup failed for %r", question[:80])
    if not results and user is not None:
        tracked = list(TrackedFiler.objects.filter(owner=user).values_list("cik", flat=True))
        query = Q(alerts__owner=user)
        for cik in tracked:
            query |= Q(filer_ciks__contains=cik)
        results += list(Filing.objects.filter(query).distinct()[:MAX_FILINGS])
    return _parsed_first(results)


def _filer_filings(cik: str) -> list[Filing]:
    found = []
    for item in sec.filer_history(cik, limit=NAME_LOOKUP_CANDIDATES):
        result = record(item, alert=False, verify_filer=True)
        if result.linked:
            found.append(result.filing)
        if len(found) >= PER_FILER:
            break
    return found


def _safe(fetch, message: str, *args) -> list[Filing]:
    """An EDGAR lookup that degrades to nothing: a chat shouldn't fail
    because the SEC was slow or the identity isn't set."""
    try:
        return fetch()
    except sec.SecNotConfigured as exc:
        logger.warning("SEC lookups are off: %s", exc)
    except Exception:
        logger.warning(message, *args, exc_info=True)
    return []


def _facts(filing: Filing) -> list[str]:
    return filing.facts or [f"{filing.title}. The filing hasn't been parsed yet; details are at {filing.url}"]


def filings_section(filings) -> str:
    if not filings:
        return (
            "SEC filings: none found for this question. The user can track a person or fund on the "
            "Filings page to get their Form 4 and Schedule 13D filings."
        )
    blocks = [f"{f.title}:\n" + "\n".join(f"- {fact}" for fact in _facts(f)) for f in filings]
    return (
        "SEC filings (Form 4 = insider trades, Schedule 13D = owning over 5% of a company; parsed from "
        "EDGAR by edgartools; these figures are exact - copy them, don't recalculate):\n" + "\n".join(blocks)
    )


def filings_answer(filings) -> str:
    """The filings in their exact parsed wording, as a Markdown reply."""
    blocks = [
        f"**{f.title}** ([SEC filing]({f.url}))\n" + "\n".join(f"- {fact}" for fact in _facts(f)) for f in filings
    ]
    return "\n\n".join(blocks)
