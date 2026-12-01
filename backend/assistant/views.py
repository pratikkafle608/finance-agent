import json
import logging

import httpx
from asgiref.sync import sync_to_async
from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from filings.services.lookup import filings_answer, filings_for_question
from market.models import Symbol

from market.tasks import enqueue

from .busy import chat_in_progress, wait_for_priming
from .context import build_context, stock_analyses
from .factcheck import contradicted_directions, contradicted_readings, misattributed_numbers, unsupported_numbers
from .intent import ADD_TRANSACTION, GENERAL, SEC_FILINGS, UPDATE_TRANSACTION, classify_intent, extract_tickers
from .ollama import async_client, is_r1, model_fields, r1_raw_fields
from .transactions import add_transaction, update_transaction
from .tasks import prime_chat as prime_chat_task
from .think import ThinkTagFilter

logger = logging.getLogger(__name__)

SYSTEM_PREAMBLE = (
    "You are Selfonomics, the user's personal finance assistant; talk to the "
    "user directly as \"you\". The context "
    "in the message is computed from the user's own imported bank transactions and "
    "records (and, where relevant, current market quotes and news). Answer "
    "the question about THIS user's money from that data: name the specific "
    "months, categories, merchants and amounts you rely on. The totals, "
    "averages and counts in the context are already calculated exactly - "
    "quote them instead of adding up rows yourself. Negative amounts are money "
    "spent, positive amounts are money received. If the data doesn't contain "
    "the answer, say so plainly instead of guessing. Give practical, tailored "
    "suggestions when asked; for investment decisions, briefly note the main "
    "risk and that this is not professional advice."
)

# Placed right before the question when the context has stock analysis: the
# libraries did the maths, the model only rewords it.
STOCK_INSTRUCTIONS = (
    "Answer using the Stock analysis above, in a short plain-English reply of a few "
    "sentences: how the stock did over the past year compared with the S&P 500, how "
    "risky it has been (volatility, worst drop, beta, Sharpe ratio) and what the trend "
    "and momentum readings say. Copy every number exactly as the analysis writes it, "
    "keeping its % sign and its up/down wording. Keep each reading's meaning: don't call "
    "a reading bullish, bearish, risky or safe unless the analysis says so, and don't "
    "confuse beta with volatility. Do not calculate new numbers, give price targets or "
    "predict future prices."
)
# Placed right before the question when it's about SEC filings.
FILINGS_INSTRUCTIONS = (
    "Answer using the SEC filings above, in a few short sentences: who filed, which form and "
    "when, which company it is about, and what they bought, sold or own. Copy share counts, "
    "prices, dollar amounts, percentages and dates exactly as written. If the filings don't "
    "answer the question, say so. Do not calculate new numbers or predict prices."
)
# Replies are capped at ASSISTANT_MAX_REPLY_TOKENS too; this keeps the model
# from being cut off mid-thought.
REPLY_STYLE = (
    "You are a concise personal finance assistant. Keep every answer short: at most "
    "about 120 words, a few sentences or up to five brief bullet points."
)
# Ollama's system message. It is identical for every chat, so it starts
# every prompt and Ollama reuses its already-processed tokens instead of
# reading it again; everything that changes comes after it.
SYSTEM_MESSAGE = f"{REPLY_STYLE}\n\n{SYSTEM_PREAMBLE}"
# Added by the server, not left to the model, so every stock answer carries it.
STOCK_DISCLAIMER = "\n\n_This describes past prices; it isn't investment advice._"


MAX_HISTORY_MESSAGES = 6
MAX_HISTORY_CHARS = 600

# Models that rejected "think" (phi3.5 and other non-reasoning models), so
# later requests don't have to fail once first.
_NO_THINKING: set[str] = set()


def clean_history(raw) -> list[dict]:
    """The last few well-formed {role, content} turns the client sent,
    each trimmed, so a long chat can't blow up the small model's context."""
    if not isinstance(raw, list):
        return []
    turns = [
        {"role": turn["role"], "content": turn["content"].strip()[:MAX_HISTORY_CHARS]}
        for turn in raw
        if isinstance(turn, dict)
        and turn.get("role") in ("user", "assistant")
        and isinstance(turn.get("content"), str)
        and turn["content"].strip()
    ]
    return turns[-MAX_HISTORY_MESSAGES:]


def build_prompt(
    message: str, context: str, history: list[dict], stock_analysis: bool = False, filings: bool = False
) -> str:
    if not context and not history:
        return message
    # Ordered from what changes least to what changes most, so consecutive
    # chats share as long a prefix (and as much reusable cache) as possible.
    sections = []
    if context:
        sections.append(f"### Context\n{context}")
    if history:
        lines = [f"{'User' if t['role'] == 'user' else 'Assistant'}: {t['content']}" for t in history]
        sections.append("### Conversation so far\n" + "\n".join(lines))
    if stock_analysis:
        sections.append(f"### How to answer\n{STOCK_INSTRUCTIONS}")
    elif filings:
        sections.append(f"### How to answer\n{FILINGS_INSTRUCTIONS}")
    sections.append(f"### Question\n{message}")
    return "\n\n".join(sections)


def analysis_answer(analyses: list[dict]) -> str:
    """The analysis in its exact library wording, as a Markdown reply."""
    blocks = [f"**{a['ticker']} ({a['name']})**\n" + "\n".join(f"- {fact}" for fact in a["facts"]) for a in analyses]
    return "\n\n".join(blocks) + STOCK_DISCLAIMER


def shared_flags(analyses: list[dict]) -> dict:
    """Verdicts every analyzed stock shares: with two stocks, "overbought"
    may be true of the other one, so only common verdicts can be checked."""
    flags = [a["flags"] for a in analyses]
    return {key: value for key, value in flags[0].items() if value is not None and all(f[key] == value for f in flags)}


def check_answer(answer: str, prompt: str, context: str, analyses: list[dict]) -> list[str]:
    """What in the model's answer the analysis doesn't support: figures it
    doesn't contain, moves in the wrong direction, readings it contradicts."""
    problems = [f"{n} isn't in the analysis" for n in unsupported_numbers(answer, prompt)]
    problems += [f"{n} has the wrong direction" for n in contradicted_directions(answer, context)]
    facts = [fact for a in analyses for fact in a["facts"]]
    problems += [f"{n} is attached to the wrong measure" for n in misattributed_numbers(answer, facts)]
    problems += [f'"{p}" contradicts the analysis' for p in contradicted_readings(answer, shared_flags(analyses))]
    return problems


# Rough prompt size in tokens (numbers and tables run ~3 characters per
# token), plus room for R1's reasoning and the answer.
_CHARS_PER_TOKEN = 3


def reply_budget(thinking: bool) -> int:
    """Tokens the model may generate: the reply, plus R1's reasoning, which
    Ollama counts against the same num_predict."""
    return settings.ASSISTANT_MAX_REPLY_TOKENS + (settings.ASSISTANT_MAX_THINKING_TOKENS if thinking else 0)


def fits_context(prompt: str, thinking: bool = False) -> bool:
    """Whether the prompt and a reply fit OLLAMA_NUM_CTX. Ollama silently
    drops the start of a prompt that doesn't, which is where the
    instructions and the user's data are."""
    size = len(SYSTEM_MESSAGE) + len(prompt)
    return size // _CHARS_PER_TOKEN + reply_budget(thinking) <= settings.OLLAMA_NUM_CTX


def wants_thinking(message: str, checked: bool) -> bool:
    """Whether a question is worth a reasoning pass. Reasoning comes before
    the first visible word and costs seconds per sentence on CPU, so only
    long questions get it. Stock and filings answers (`checked`) never do:
    the server already did the maths and fact-checks the wording."""
    if checked or settings.OLLAMA_MODEL in _NO_THINKING:
        return False
    return len(message.split()) >= settings.ASSISTANT_THINK_MIN_WORDS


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
async def prime_chat(request):
    """Called when the chat page opens: reads the user's context into Ollama
    in the background (see prime.py) so their first question starts faster."""
    user = await sync_to_async(lambda: request.user if request.user.is_authenticated else None)()
    if user is None:
        return JsonResponse({"primed": False}, status=200)
    queued = await sync_to_async(enqueue)(prime_chat_task, user.pk)
    return JsonResponse({"primed": queued}, status=202 if queued else 200)


def _command_response(user, intent: str, message: str):
    """Runs an add/update-transaction command and streams its reply in the
    same event format as a model answer, so the client needs no special case."""
    handler = add_transaction if intent == ADD_TRANSACTION else update_transaction

    async def event_stream():
        yield f"event: meta\ndata: {json.dumps({'intent': intent, 'tickers': []})}\n\n"
        try:
            outcome = await sync_to_async(handler)(user, message)
            yield f"data: {json.dumps({'token': outcome.reply})}\n\n"
        except Exception:
            logger.exception("transaction command failed")
            yield f"event: error\ndata: {json.dumps({'error': 'could not save that transaction'})}\n\n"
        yield "event: done\ndata: {}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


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

    history = clean_history(payload.get("history"))
    user = await sync_to_async(lambda: request.user if request.user.is_authenticated else None)()
    known = await sync_to_async(_known_tickers)()
    tickers = extract_tickers(message, known)
    intent = classify_intent(message, tickers)
    if intent in (ADD_TRANSACTION, UPDATE_TRANSACTION) and user is not None:
        return _command_response(user, intent, message)
    if intent in (ADD_TRANSACTION, UPDATE_TRANSACTION):
        intent = GENERAL
    if intent == GENERAL:
        # Follow-ups ("what about dining?") inherit the topic of the last
        # question that had one, so they still get grounded context.
        for turn in reversed(history):
            if turn["role"] != "user":
                continue
            previous_tickers = extract_tickers(turn["content"], known)
            previous_intent = classify_intent(turn["content"], previous_tickers)
            if previous_intent != GENERAL:
                intent, tickers = previous_intent, tickers or previous_tickers
                break
    previous_question = next((t["content"] for t in reversed(history) if t["role"] == "user"), "")

    async def event_stream():
        nonlocal intent
        # Sent before the data lookups below (EDGAR, Yahoo, the database),
        # so the page shows progress the moment the question is sent.
        yield f"event: status\ndata: {json.dumps({'status': 'reading'})}\n\n"
        # Filings questions may fetch from EDGAR; any other question only gets
        # stored filings by a filer it names ("is Icahn still buying?").
        try:
            filings = await sync_to_async(filings_for_question)(user, message, tickers, intent == SEC_FILINGS)
            if filings and intent == GENERAL:
                intent = SEC_FILINGS
            analyses = [] if intent == SEC_FILINGS else await sync_to_async(stock_analyses)(user, intent, tickers)
            context = await sync_to_async(build_context)(
                user, intent, tickers, message, previous_question, analyses, filings
            )
        except Exception:
            # The response has already started, so report it in the stream.
            logger.exception("could not gather the chat's context")
            yield f"event: error\ndata: {json.dumps({'error': 'could not read your data'})}\n\n"
            yield "event: done\ndata: {}\n\n"
            return
        filings_question = intent == SEC_FILINGS and bool(filings)
        prompt = build_prompt(message, context, history, stock_analysis=bool(analyses), filings=filings_question)

        yield f"event: meta\ndata: {json.dumps({'intent': intent, 'tickers': tickers})}\n\n"
        if analyses:
            # The exact figures, shown beside whatever the model writes.
            yield f"event: analysis\ndata: {json.dumps({'stocks': analyses})}\n\n"

        think_filter = ThinkTagFilter()
        url = f"{settings.OLLAMA_HOST}/api/generate"
        thinking = wants_thinking(message, checked=bool(analyses) or filings_question)
        # R1 gets raw requests (see ollama.r1_raw_fields): its template
        # ignores think=false, and Ollama has no separate cap for reasoning,
        # so R1 could spend the whole budget thinking and leave no room to
        # answer. Its reasoning, when wanted, is a request of its own that
        # stops at </think> or the budget - ending normally, in the same
        # Ollama slot - and the answer follows it, reading only "</think>"
        # beyond the cache. Without reasoning, the answer starts at once.
        r1_reasoning = thinking and is_r1()
        if r1_reasoning:
            prompt_fields = r1_raw_fields(SYSTEM_MESSAGE, prompt, reasoning=True)
        elif is_r1():
            prompt_fields = r1_raw_fields(SYSTEM_MESSAGE, prompt)
        else:
            prompt_fields = {"prompt": prompt, "system": SYSTEM_MESSAGE}
            if settings.OLLAMA_MODEL not in _NO_THINKING:
                # Reasoning models stream their thinking separately.
                prompt_fields["think"] = thinking
        if r1_reasoning:
            options = model_fields(num_predict=settings.ASSISTANT_MAX_THINKING_TOKENS, stop=["</think>"])
        else:
            options = model_fields(num_predict=reply_budget(thinking))
        body = {**prompt_fields, "stream": True, **options}
        if not fits_context(prompt, thinking):
            logger.warning("chat prompt (%d chars) may not fit OLLAMA_NUM_CTX=%d", len(prompt), settings.OLLAMA_NUM_CTX)
        error = None
        cut_off = False
        answer = []
        thoughts = []

        try:
            # Marked as running so news summaries wait until the reply is done.
            async with chat_in_progress():
                if user is not None:
                    # If the page is still priming this user's context, let
                    # it finish: the question then reuses it.
                    await wait_for_priming(user.pk)
                client = async_client()
                while True:
                    async with client.stream("POST", url, json=body) as response:
                        if response.status_code != 200:
                            raw = (await response.aread()).decode(errors="replace")
                            reason = _ollama_error(raw)
                            if "think" in body and "does not support thinking" in reason:
                                del body["think"]
                                _NO_THINKING.add(settings.OLLAMA_MODEL)
                                body["options"]["num_predict"] = reply_budget(thinking=False)
                                continue
                            error = f"model server returned {response.status_code}: {reason}"
                        else:
                            async for line in response.aiter_lines():
                                if not line:
                                    continue
                                data = json.loads(line)
                                if "error" in data:
                                    error = str(data["error"])
                                    break
                                reasoning = data.get("thinking") or (data.get("response", "") if r1_reasoning else "")
                                if reasoning:
                                    # The model's reasoning (Ollama's thinking field, or
                                    # R1's raw reasoning request); the UI shows it in a
                                    # collapsible panel.
                                    thoughts.append(reasoning)
                                    yield f"event: thinking\ndata: {json.dumps({'token': reasoning})}\n\n"
                                visible = "" if r1_reasoning else think_filter.feed(data.get("response", ""))
                                if not answer:
                                    # R1 opens with blank lines when it skips thinking.
                                    visible = visible.lstrip()
                                if visible:
                                    answer.append(visible)
                                    yield f"data: {json.dumps({'token': visible})}\n\n"
                                if data.get("done"):
                                    # Hit the reply (and thinking) budget.
                                    cut_off = data.get("done_reason") == "length" and not r1_reasoning
                                    break
                            if r1_reasoning and error is None:
                                # Reasoning done (or out of budget): now the answer.
                                r1_reasoning = False
                                body = {
                                    **r1_raw_fields(SYSTEM_MESSAGE, prompt, thoughts="".join(thoughts)),
                                    "stream": True,
                                    **model_fields(num_predict=reply_budget(thinking=False)),
                                }
                                continue
                    break
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            logger.warning("chat stream from Ollama failed", exc_info=True)
            error = f"model server unavailable ({type(exc).__name__})"

        # Always end the stream the same way: any text still held back, then
        # the error (if the model failed partway), then done, so clients can
        # stop waiting.
        tail = think_filter.flush() + ("…" if cut_off else "")
        if tail:
            answer.append(tail)
            yield f"data: {json.dumps({'token': tail})}\n\n"
        if analyses:
            # The model only rewords the analysis; if it changed a figure (or
            # wrote nothing), the exact library wording replaces its answer.
            text = "".join(answer)
            problems = check_answer(text, prompt, context, analyses) if text.strip() else ["the model gave no answer"]
            if problems:
                logger.info("replacing stock answer: %s", "; ".join(problems))
                replacement = {"content": analysis_answer(analyses), "problems": problems}
                yield f"event: replace\ndata: {json.dumps(replacement)}\n\n"
            else:
                yield f"data: {json.dumps({'token': STOCK_DISCLAIMER})}\n\n"
        elif filings_question:
            # Same check for filings: a share count or price the filings
            # don't contain means the model misread them (and if the model
            # failed, the parsed filings still answer the question).
            text = "".join(answer)
            problems = [f"{n} isn't in the filings" for n in unsupported_numbers(text, prompt)]
            if not text.strip():
                problems = ["the model gave no answer"]
            if problems:
                logger.info("replacing filings answer: %s", "; ".join(problems))
                replacement = {"content": filings_answer(filings), "problems": problems}
                yield f"event: replace\ndata: {json.dumps(replacement)}\n\n"
        if error:
            yield f"event: error\ndata: {json.dumps({'error': error})}\n\n"
        yield "event: done\ndata: {}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response
