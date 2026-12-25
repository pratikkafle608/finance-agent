"""Has Ollama read a user's data when the chat page opens, before they ask.

Reading the prompt is most of the wait on a CPU. Finance questions all start
with the same text (instructions, balances, totals), and Ollama skips the
part of a prompt it has just read, so sending that opening early means the
first question only pays for what is specific to it. The prompts themselves,
and so the answers, are unchanged.
"""

import logging

import httpx
import redis
from django.conf import settings

from . import busy
from .context import opening_context
from .ollama import model_fields

logger = logging.getLogger(__name__)

PRIMED_KEY = "assistant:primed:{user_id}"
# Only stops page reloads from queueing up. Priming again later costs almost
# nothing if Ollama still remembers the text, and is needed if it doesn't.
PRIMED_TTL_SECONDS = 60
TIMEOUT_SECONDS = 300.0


def prime(user) -> bool:
    """Returns False when there was no need, or Ollama couldn't be reached."""
    from .views import REPLY_STYLE, prompt_opening  # imported here: views -> tasks -> prime would be a cycle

    if busy.chat_active():
        return False  # Ollama runs one request at a time; don't make a chat wait
    try:
        if not busy._client().set(PRIMED_KEY.format(user_id=user.pk), 1, nx=True, ex=PRIMED_TTL_SECONDS):
            return False
    except redis.RedisError:
        return False  # can't tell whether a chat is running, so stay out of the way
    busy.hold_model(int(TIMEOUT_SECONDS))
    body = {
        "prompt": prompt_opening(opening_context(user)),
        "system": REPLY_STYLE,
        "stream": False,
        **model_fields(num_predict=1),
    }
    try:
        httpx.post(f"{settings.OLLAMA_HOST}/api/generate", json=body, timeout=TIMEOUT_SECONDS).raise_for_status()
    except httpx.HTTPError:
        logger.warning("could not prime the chat for user %s", user.pk, exc_info=True)
        return False
    finally:
        busy.hold_model()
    return True
