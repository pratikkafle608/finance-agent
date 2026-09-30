import json
import logging

import httpx
from asgiref.sync import sync_to_async
from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from market.models import Symbol

from .context import build_context
from .intent import classify_intent, extract_tickers
from .think import ThinkTagFilter

logger = logging.getLogger(__name__)

SYSTEM_PREAMBLE = (
    "You are a personal finance assistant. The context below holds the user's "
    "own financial records and, where relevant, current market quotes and news "
    "headlines. Tailor your answer to this user: relate any market information "
    "to their balances, cash flow, spending and budgets, and cite the specific "
    "numbers you rely on. Use only the context data; if it doesn't contain the "
    "answer, say so plainly instead of guessing. For investment decisions, "
    "briefly note the main risk and that this is not professional advice."
)


def _known_tickers() -> frozenset:
    return frozenset(Symbol.objects.values_list("ticker", flat=True))


def _ollama_error(raw: str) -> str:
    """Ollama reports failures as {"error": "..."}; fall back to the raw body."""
    try:
        return str(json.loads(raw)["error"])
    except (ValueError, KeyError, TypeError):
        return raw[:200]


@require_GET
async def model_health(request):
    url = f"{settings.OLLAMA_HOST}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPError as exc:
        return JsonResponse({"status": "unreachable", "error": str(exc)}, status=503)

    available_models = [model.get("name") for model in data.get("models", [])]
    return JsonResponse(
        {
            "status": "ok",
            "configured_model": settings.OLLAMA_MODEL,
            "available_models": available_models,
        }
    )


@csrf_exempt
@require_POST
async def chat(request):
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid JSON body"}, status=400)

    message = (payload.get("message") or "").strip()
    if not message:
        return JsonResponse({"error": "'message' is required"}, status=400)

    user = await sync_to_async(lambda: request.user if request.user.is_authenticated else None)()
    tickers = extract_tickers(message, await sync_to_async(_known_tickers)())
    intent = classify_intent(message, tickers)
    context = await sync_to_async(build_context)(user, intent, tickers)
    prompt = message
    if context:
        prompt = f"{SYSTEM_PREAMBLE}\n\n### Context\n{context}\n\n### Question\n{message}"

    async def event_stream():
        yield f"event: meta\ndata: {json.dumps({'intent': intent, 'tickers': tickers})}\n\n"

        think_filter = ThinkTagFilter()
        url = f"{settings.OLLAMA_HOST}/api/generate"
        body = {"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": True}
        error = None

        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("POST", url, json=body) as response:
                    if response.status_code != 200:
                        raw = (await response.aread()).decode(errors="replace")
                        error = f"model server returned {response.status_code}: {_ollama_error(raw)}"
                    else:
                        async for line in response.aiter_lines():
                            if not line:
                                continue
                            data = json.loads(line)
                            if "error" in data:
                                error = str(data["error"])
                                break
                            visible = think_filter.feed(data.get("response", ""))
                            if visible:
                                yield f"data: {json.dumps({'token': visible})}\n\n"
                            if data.get("done"):
                                break
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            logger.warning("chat stream from Ollama failed", exc_info=True)
            error = f"model server unavailable ({type(exc).__name__})"

        # Always end the stream the same way: any text still held back, then
        # the error (if the model failed partway), then done, so clients can
        # stop waiting.
        tail = think_filter.flush()
        if tail:
            yield f"data: {json.dumps({'token': tail})}\n\n"
        if error:
            yield f"event: error\ndata: {json.dumps({'error': error})}\n\n"
        yield "event: done\ndata: {}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response
