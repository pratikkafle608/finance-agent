"""Request fields every Ollama call shares, so one loaded model serves them all.

Ollama reloads the model whenever a request asks for a different context
size, and on CPU a reload takes as long as a reply. Chat, news summaries and
the warm-up therefore all ask for the same window, and keep_alive keeps the
model in memory between requests instead of unloading it after 5 minutes.
"""

import logging

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


def model_fields(**options) -> dict:
    loading = {"num_ctx": settings.OLLAMA_NUM_CTX}
    if settings.OLLAMA_NUM_THREAD > 0:
        loading["num_thread"] = settings.OLLAMA_NUM_THREAD
    return {
        "model": settings.OLLAMA_MODEL,
        "keep_alive": settings.OLLAMA_KEEP_ALIVE,
        "options": {**loading, **options},
    }


def warm_up() -> bool:
    """Loads the model with the shared settings (a request with no prompt
    only loads it), so the first chat after a restart doesn't wait for it.
    Returns immediately when the model is already loaded."""
    try:
        response = httpx.post(f"{settings.OLLAMA_HOST}/api/generate", json=model_fields(), timeout=300.0)
        response.raise_for_status()
    except httpx.HTTPError:
        logger.warning("could not load %s into Ollama", settings.OLLAMA_MODEL, exc_info=True)
        return False
    return True
