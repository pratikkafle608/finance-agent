"""Request fields and the HTTP client every Ollama call shares, so one loaded
model serves them all.

Ollama reloads the model whenever a request asks for different runner
settings (context size, thread count), and on CPU a reload
takes as long as a reply. Chat, news summaries and the warm-up therefore all
send the same settings, and keep_alive keeps the model in memory between
requests instead of unloading it after 5 minutes.
"""

import asyncio
import logging
import weakref

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


def runner_options() -> dict:
    """Options that decide how the model is loaded; every request must send
    the same ones or Ollama reloads it."""
    options = {"num_ctx": settings.OLLAMA_NUM_CTX}
    if settings.OLLAMA_NUM_THREAD > 0:
        options["num_thread"] = settings.OLLAMA_NUM_THREAD
    return options


def model_fields(**options) -> dict:
    return {
        "model": settings.OLLAMA_MODEL,
        "keep_alive": settings.OLLAMA_KEEP_ALIVE,
        "options": {**runner_options(), **options},
    }


# One client per event loop (uvicorn runs one per worker), so chats reuse an
# open connection to Ollama instead of reconnecting for every message.
_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()


def async_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=None, limits=httpx.Limits(keepalive_expiry=300))
        _clients[loop] = client
    return client


# DeepSeek-R1's chat markers, as its template writes them.
R1_USER = "<｜User｜>"
R1_ASSISTANT = "<｜Assistant｜>"
# An empty reasoning block: R1 continues straight with the answer.
R1_SKIP_THINKING = "<think>\n\n</think>\n\n"
# How R1's template opens a reply it should reason in.
R1_OPEN_THINKING = "<think>\n"


def is_r1() -> bool:
    """DeepSeek-R1 always reasons first: its template ignores Ollama's
    think=false, and the reasoning then arrives as hidden <think> text."""
    return "deepseek-r1" in settings.OLLAMA_MODEL.lower()


def r1_raw_fields(
    system: str, prompt: str, answer: bool = True, thoughts: str = "", reasoning: bool = False
) -> dict:
    """A raw request laid out exactly as R1's template would, so it shares
    Ollama's cache with templated requests. By default the reply opens with
    a closed reasoning block - empty, or the `thoughts` R1 already wrote -
    and R1 goes straight to the answer. With `reasoning`, the block is left
    open for R1 to reason in; without `answer`, the text stops after the
    user's part (for priming the cache)."""
    text = f"{system}{R1_USER}{prompt}"
    if reasoning:
        text += f"{R1_ASSISTANT}{R1_OPEN_THINKING}"
    elif answer and thoughts.strip():
        # Exactly the text R1 generated, so its tokens are still cached.
        newline = "" if thoughts.endswith("\n") else "\n"
        text += f"{R1_ASSISTANT}{R1_OPEN_THINKING}{thoughts}{newline}</think>\n\n"
    elif answer:
        text += f"{R1_ASSISTANT}{R1_SKIP_THINKING}"
    return {"prompt": text, "raw": True}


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
