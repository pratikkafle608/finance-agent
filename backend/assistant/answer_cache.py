"""Remembers finished chat answers in Redis, so repeating a question is instant.

The key covers everything the model would be given: the model and its
settings, the instructions, the user's data as written into the prompt, the
conversation and the question. Any change to that data (a new transaction, an
edited budget, a fresh quote) therefore misses, and a saved answer is never
older than the figures in it. The date is included because answers may say
"today".
"""

import hashlib
import json
import logging
import re
from datetime import date

import redis
from django.conf import settings

from . import busy
from .intent import ACCOUNT_BALANCE, BUDGET_STATUS, MARKET, SEC_FILINGS, SPENDING_SUMMARY, TRANSACTION_SEARCH

logger = logging.getLogger(__name__)

KEY_PREFIX = "assistant:answer:"
# Raise when answers are checked or worded differently by the server.
VERSION = 1

# Questions answered from the user's records alone. Advice isn't here: what
# the user said earlier in the chat ("I have two kids") may matter to it.
_LOOKUP_INTENTS = {ACCOUNT_BALANCE, BUDGET_STATUS, MARKET, SEC_FILINGS, SPENDING_SUMMARY, TRANSACTION_SEARCH}
_REFERS_BACK = re.compile(
    r"^\s*(and|but|so|then|ok|okay|yes|no|why|what about|how about)\b"
    r"|\b(it|its|that|those|them|they|their|these|he|she|his|her|ones?|same|instead|again|also|else|too|previous|"
    r"earlier|before|above|other|others|another|more|less|compared?|you)\b"
    r"|\bthis\b(?!\s+(week|month|quarter|year)\b)",
    re.IGNORECASE,
)


def stands_alone(message: str, own_intent: str) -> bool:
    """Whether the question means the same whatever was said before it."""
    return own_intent in _LOOKUP_INTENTS and not _REFERS_BACK.search(message)


def _normalized(message: str) -> str:
    return " ".join(message.casefold().split()).rstrip("?!. ")


def answer_key(user_id, message: str, context: str, history: list[dict], request: dict) -> str:
    """`request` is the rest of what is sent to the model (settings, system
    message, answer instructions)."""
    parts = [VERSION, date.today().isoformat(), user_id, _normalized(message), context, history, request]
    return KEY_PREFIX + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


async def load(key: str) -> dict | None:
    """{"thinking", "content", "problems"} as saved, or None."""
    if settings.ASSISTANT_ANSWER_CACHE_SECONDS <= 0:
        return None
    client = busy._async_client()
    try:
        raw = await client.get(key)
        return json.loads(raw) if raw else None
    except (redis.RedisError, ValueError):
        logger.warning("could not read a saved answer", exc_info=True)
        return None
    finally:
        await client.aclose()


async def save(key: str, thinking: str, content: str, problems: list[str]) -> None:
    if settings.ASSISTANT_ANSWER_CACHE_SECONDS <= 0:
        return
    client = busy._async_client()
    try:
        value = json.dumps({"thinking": thinking, "content": content, "problems": problems})
        await client.set(key, value, ex=settings.ASSISTANT_ANSWER_CACHE_SECONDS)
    except redis.RedisError:
        logger.warning("could not save an answer", exc_info=True)
    finally:
        await client.aclose()
