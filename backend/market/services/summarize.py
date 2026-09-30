import logging
import re

import httpx
from django.conf import settings

from assistant.think import ThinkTagFilter

logger = logging.getLogger(__name__)

MAX_HEADLINE_CHARS = 200

_PROMPT_TEMPLATE = (
    "Summarize the following financial news article as ONE concise headline "
    "sentence of at most 25 words. Reply with only that sentence, no preamble "
    "or labels.\n\n"
    "Title: {title}\n"
    "Article: {body}\n"
)

# Labels / wrappers the model sometimes adds despite the instruction.
_LABEL_PREFIX = re.compile(r"^(\*\*)?(headline|summary|one[- ]sentence summary)\s*:?\s*(\*\*)?\s*:?\s*", re.IGNORECASE)
# A sentence break needs 3+ lowercase letters or digits before the period, so
# abbreviations like "U.S." or "Inc." don't end the headline early.
_SENTENCE_END = re.compile(r"(?<=[a-z0-9]{3}[.!?])\s+(?=[A-Z])")


def clean_headline(text: str) -> str:
    """Reduces raw model output to a single short sentence."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return ""
    headline = _LABEL_PREFIX.sub("", lines[0]).strip().strip("*\"'“”").strip()
    headline = _SENTENCE_END.split(headline, maxsplit=1)[0]
    if len(headline) > MAX_HEADLINE_CHARS:
        headline = headline[: MAX_HEADLINE_CHARS - 1].rsplit(" ", 1)[0] + "…"
    return headline


def summarize_news(title: str, body: str) -> str:
    """One-sentence headline for a news item via the configured Ollama model
    (deepseek-r1:1.5b by default), with its <think> reasoning stripped out.
    Returns "" if Ollama is unreachable so the item can be retried later.
    """
    prompt = _PROMPT_TEMPLATE.format(title=title, body=body or title)
    url = f"{settings.OLLAMA_HOST}/api/generate"

    try:
        response = httpx.post(
            url,
            json={
                "model": settings.OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                # R1 reasons before answering; leave room for that plus the headline.
                "options": {"temperature": 0.2, "num_predict": 1024},
            },
            # CPU inference of the reasoning pass takes ~20s, more under load.
            timeout=300.0,
        )
        response.raise_for_status()
        raw_text = response.json().get("response", "")
    except httpx.HTTPError:
        logger.warning("Ollama summarization failed", exc_info=True)
        return ""

    think_filter = ThinkTagFilter()
    return clean_headline(think_filter.feed(raw_text) + think_filter.flush())
