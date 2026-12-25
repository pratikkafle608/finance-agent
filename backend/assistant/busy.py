"""Lets news summaries step aside while someone is chatting.

Ollama handles one request at a time (OLLAMA_NUM_PARALLEL=1), so a summary
that starts mid-chat makes the user wait for it. Each chat holds a key in
Redis while it streams; the summarizer checks for one before each article
and defers the rest if a chat is running. A key per chat (rather than a
counter) means a crashed worker can't leave the count wrong: its key just
expires.
"""

import logging
import uuid
from contextlib import asynccontextmanager

import redis
import redis.asyncio
from django.conf import settings

logger = logging.getLogger(__name__)

KEY_PREFIX = "assistant:chat:"
# Longer than any chat reply; only matters if a worker dies mid-chat.
KEY_TTL_SECONDS = 600
# Ollama skips re-reading the start of a prompt it has just seen, until it
# runs something else. Summaries leave it alone this long after a chat reply
# or priming (see prime.py), so the next question still benefits.
HOLD_KEY = "assistant:hold"
HOLD_SECONDS = 120


def _async_client():
    return redis.asyncio.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)


def _client():
    return redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)


@asynccontextmanager
async def chat_in_progress():
    """Marks a chat as running for its duration. If Redis is down the chat
    still goes ahead; summaries just won't know to wait."""
    client = _async_client()
    key = f"{KEY_PREFIX}{uuid.uuid4().hex}"
    marked = False
    try:
        try:
            await client.set(key, 1, ex=KEY_TTL_SECONDS)
            marked = True
        except redis.RedisError:
            logger.warning("could not mark chat as running; summaries won't defer to it", exc_info=True)
        yield
    finally:
        if marked:
            try:
                await client.set(HOLD_KEY, 1, ex=HOLD_SECONDS)
                await client.delete(key)
            except redis.RedisError:
                logger.warning("could not clear chat marker; it expires on its own", exc_info=True)
        await client.aclose()


def hold_model(seconds: int = HOLD_SECONDS) -> None:
    try:
        _client().set(HOLD_KEY, 1, ex=seconds)
    except redis.RedisError:
        logger.warning("could not hold summaries back", exc_info=True)


def summaries_should_wait() -> bool:
    try:
        return bool(_client().exists(HOLD_KEY)) or chat_active()
    except redis.RedisError:
        logger.warning("could not check whether the model is held", exc_info=True)
        return False


def chat_active() -> bool:
    try:
        return next(_client().scan_iter(match=f"{KEY_PREFIX}*"), None) is not None
    except redis.RedisError:
        logger.warning("could not check for running chats", exc_info=True)
        return False
