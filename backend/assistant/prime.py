"""Reads a user's chat context into Ollama before they ask anything.

Every signed-in finance question starts with the same text: the system
message, then the user's balances, totals, budgets and goals (see
context.stable_context). Ollama keeps the processed tokens of each slot's
last prompt and only reads what differs, so sending that opening once when
the chat page opens means the first question only pays for its own rows -
seconds instead of most of a minute on a laptop CPU. With
OLLAMA_NUM_PARALLEL=2 the primed slot stays in memory while news summaries
use the other one.
"""

import hashlib
import logging

import httpx
import redis
from django.conf import settings

from . import busy
from .context import stable_context
from .ollama import is_r1, model_fields, r1_raw_fields

logger = logging.getLogger(__name__)

# Held while priming; under the chat prefix so news summaries wait for it too.
PRIMING_KEY = busy.KEY_PREFIX + "prime:{user_id}"
PRIMING_TTL_SECONDS = 180
# The prefix last primed for a user, so reopening the page doesn't redo it.
PRIMED_KEY = "assistant:primed:{user_id}"
PRIMED_TTL_SECONDS = 10 * 60


def chat_prefix(user) -> str:
    """The start of the prompt build_prompt makes for this user's finance
    questions."""
    return f"### Context\n{stable_context(user)}"


def prime(user) -> bool:
    """Sends the user's chat prefix to Ollama. Returns False when the same
    prefix was primed recently or Ollama couldn't be reached."""
    from .views import SYSTEM_MESSAGE  # imported here: views -> tasks -> prime would be a cycle

    prefix = chat_prefix(user)
    digest = hashlib.sha1(f"{settings.OLLAMA_MODEL}\n{SYSTEM_MESSAGE}\n{prefix}".encode()).hexdigest()
    client = busy._client()
    primed_key = PRIMED_KEY.format(user_id=user.pk)
    priming_key = PRIMING_KEY.format(user_id=user.pk)
    try:
        if (client.get(primed_key) or b"").decode() == digest:
            return False
        client.set(priming_key, 1, ex=PRIMING_TTL_SECONDS)
    except redis.RedisError:
        logger.warning("could not check chat priming state", exc_info=True)

    if is_r1():
        # Stops right after the prefix, exactly where every chat continues.
        prompt_fields = r1_raw_fields(SYSTEM_MESSAGE, prefix, answer=False)
    else:
        prompt_fields = {"system": SYSTEM_MESSAGE, "prompt": prefix}
    body = {**prompt_fields, "stream": False, **model_fields(num_predict=1)}
    try:
        response = httpx.post(f"{settings.OLLAMA_HOST}/api/generate", json=body, timeout=PRIMING_TTL_SECONDS)
        response.raise_for_status()
        ok = True
    except httpx.HTTPError:
        logger.warning("could not prime the chat for user %s", user.pk, exc_info=True)
        ok = False
    finally:
        try:
            client.delete(priming_key)
        except redis.RedisError:
            pass
    if ok:
        try:
            client.set(primed_key, digest, ex=PRIMED_TTL_SECONDS)
        except redis.RedisError:
            pass
    return ok
