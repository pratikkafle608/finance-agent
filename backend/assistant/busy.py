"""Lets news summaries step aside while someone is chatting.

On a CPU, a summary that runs mid-chat slows the reply (with one Ollama
slot the chat waits for it; with two they share the cores). Each chat holds a key in
Redis while it streams; the summarizer checks for one before each article
and defers the rest if a chat is running. A key per chat (rather than a
counter) means a crashed worker can't leave the count wrong: its key just
expires.
"""

import asyncio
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
                await client.delete(key)
            except redis.RedisError:
                logger.warning("could not clear chat marker; it expires on its own", exc_info=True)
        await client.aclose()


def chat_active() -> bool:
    try:
        return next(_client().scan_iter(match=f"{KEY_PREFIX}*"), None) is not None
    except redis.RedisError:
        logger.warning("could not check for running chats", exc_info=True)
        return False


async def wait_for_priming(user_id, timeout: float = 120.0, poll: float = 0.5) -> None:
    """Waits while this user's chat context is being primed (see prime.py),
    so the question lands on the primed slot instead of reading everything
    again alongside it. Gives up after `timeout` or if Redis is down."""
    key = f"{KEY_PREFIX}prime:{user_id}"
    client = _async_client()
    try:
        waited = 0.0
        while waited < timeout and await client.exists(key):
            await asyncio.sleep(poll)
            waited += poll
    except redis.RedisError:
        logger.warning("could not check for chat priming", exc_info=True)
    finally:
        await client.aclose()
