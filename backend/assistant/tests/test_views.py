import json
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from accounts.models import Account
from assistant.busy import chat_active
from assistant.views import (
    MAX_HISTORY_CHARS,
    MAX_HISTORY_MESSAGES,
    SYSTEM_MESSAGE,
    build_prompt,
    clean_history,
    shared_flags,
)

from assistant.ollama import R1_ASSISTANT, R1_SKIP_THINKING, R1_USER

from .fake_redis import fake_redis

_RealAsyncClient = httpx.AsyncClient
_module_patches = ExitStack()


def setUpModule():
    # Every chat marks itself running in Redis; keep that in memory.
    _module_patches.enter_context(fake_redis())


def tearDownModule():
    _module_patches.close()


@contextmanager
def fake_ollama(handler):
    """Routes the views' outgoing httpx calls to `handler` instead of Ollama."""

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return _RealAsyncClient(*args, **kwargs)

    # Chats share one client per event loop; model health opens its own.
    with mock.patch("assistant.views.async_client", side_effect=lambda: client_factory(timeout=None)), \
            mock.patch("assistant.views.httpx.AsyncClient", side_effect=client_factory):
        yield


def ndjson(*chunks):
    lines = [json.dumps({"response": chunk, "done": False}) for chunk in chunks]
    lines.append(json.dumps({"response": "", "done": True}))
    return "\n".join(lines).encode()


def question_of(body: dict) -> str:
    """The prompt the view built, whether it was sent through the model's
    template or (for R1 answering without reasoning) laid out raw."""
    if not body.get("raw"):
        return body["prompt"]
    return body["prompt"].split(R1_USER, 1)[1].split(R1_ASSISTANT, 1)[0]


def parse_sse(body: bytes, keep_status: bool = False):
    """The stream's (event, data) pairs. The progress event every chat opens
    with is dropped unless asked for, so tests can look at what follows it."""
    events = []
    for block in body.decode().strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields.get("event", "message"), json.loads(fields["data"])))
    return [e for e in events if keep_status or e[0] != "status"]


class ChatViewTests(TestCase):
    def setUp(self):
        self.captured = []

    def handler(self, request):
        self.captured.append(json.loads(request.content))
        return httpx.Response(200, content=ndjson("<think>plan the", " answer</think>", "Hi ", "there!"))

    async def chat(self, payload, raw=None):
        response = await self.async_client.post(
            "/api/chat/", data=raw if raw is not None else json.dumps(payload), content_type="application/json"
        )
        if not response.streaming:
            return response, None
        body = b"".join([chunk async for chunk in response.streaming_content])
        return response, parse_sse(body)

    async def test_leading_blank_lines_are_not_sent_as_the_first_words(self):
        def handler(request):
            return httpx.Response(200, content=ndjson("\n\n", "  You spent", " 10.00.\n\nDone."))

        events = await self.stream_with(handler)
        tokens = [d["token"] for e, d in events if e == "message"]
        self.assertTrue(tokens[0].startswith("You"))
        # Blank lines inside the answer are kept.
        self.assertEqual("".join(tokens), "You spent 10.00.\n\nDone.")

    async def test_streams_meta_tokens_and_done_without_reasoning(self):
        with fake_ollama(self.handler):
            response, events = await self.chat({"message": "what is inflation"})
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertEqual(events[0], ("meta", {"intent": "general", "tickers": []}))
        self.assertEqual(events[-1], ("done", {}))
        text = "".join(data["token"] for event, data in events if event == "message")
        self.assertEqual(text, "Hi there!")

    async def test_progress_is_reported_before_any_data_is_read(self):
        with fake_ollama(self.handler):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": "what is inflation"}), content_type="application/json"
            )
            stream = response.streaming_content
            first = await anext(stream)
            # Nothing has asked the model anything yet.
            self.assertEqual(self.captured, [])
            rest = b"".join([chunk async for chunk in stream])
        events = parse_sse(first + rest, keep_status=True)
        self.assertEqual(events[0], ("status", {"status": "reading"}))
        self.assertEqual(events[1][0], "meta")

    async def test_context_failure_ends_the_stream_with_an_error(self):
        with fake_ollama(self.handler), mock.patch("assistant.views.build_context", side_effect=RuntimeError("db")):
            with self.assertLogs("assistant.views", "ERROR"):
                _, events = await self.chat({"message": "what is inflation"})
        self.assertEqual(events, [("error", {"error": "could not read your data"}), ("done", {})])
        self.assertEqual(self.captured, [])

    async def test_anonymous_general_question_is_sent_unchanged(self):
        with fake_ollama(self.handler):
            await self.chat({"message": "what is inflation"})
        self.assertEqual(question_of(self.captured[0]), "what is inflation")
        self.assertTrue(self.captured[0]["stream"])

    @override_settings(
        OLLAMA_NUM_CTX=4096,
        OLLAMA_NUM_THREAD=0,
        OLLAMA_KEEP_ALIVE=-1,
        ASSISTANT_MAX_REPLY_TOKENS=300,
        ASSISTANT_MAX_THINKING_TOKENS=384,
    )
    @override_settings(OLLAMA_MODEL="deepseek-r1:1.5b")
    async def test_short_question_to_r1_opens_with_an_empty_reasoning_block(self):
        with mock.patch("assistant.views._NO_THINKING", set()), fake_ollama(self.handler):
            await self.chat({"message": "what is inflation"})
        body = self.captured[0]
        self.assertEqual(body["options"], {"num_ctx": 4096, "num_predict": 300})
        self.assertEqual(body["keep_alive"], -1)
        # R1's template ignores think=false, so the request is laid out raw:
        # the same system message every time (so Ollama can reuse its cache),
        # then the question, then an empty reasoning block to answer at once.
        self.assertIs(body["raw"], True)
        self.assertNotIn("think", body)
        self.assertEqual(
            body["prompt"], f"{SYSTEM_MESSAGE}{R1_USER}what is inflation{R1_ASSISTANT}{R1_SKIP_THINKING}"
        )

    @override_settings(
        OLLAMA_MODEL="deepseek-r1:1.5b",
        ASSISTANT_THINK_MIN_WORDS=3,
        ASSISTANT_MAX_THINKING_TOKENS=256,
        ASSISTANT_MAX_REPLY_TOKENS=300,
    )
    async def test_r1_reasons_within_its_budget_then_answers_from_that_reasoning(self):
        def handler(request):
            body = json.loads(request.content)
            self.captured.append(body)
            text = "Dining grew. Cut it." if len(self.captured) == 1 else "Cut dining."
            lines = [json.dumps({"response": text, "done": False}), json.dumps({"response": "", "done": True})]
            return httpx.Response(200, content="\n".join(lines).encode())

        with mock.patch("assistant.views._NO_THINKING", set()), fake_ollama(handler):
            _, events = await self.chat({"message": "how should I save more"})
        self.assertEqual("".join(d["token"] for e, d in events if e == "thinking"), "Dining grew. Cut it.")
        self.assertEqual("".join(d["token"] for e, d in events if e == "message"), "Cut dining.")
        reasoning, answer = self.captured
        # Reasoning is its own request, ending at </think> or the budget, so
        # it finishes normally (no cancelled request) in the slot it used.
        self.assertIs(reasoning["raw"], True)
        self.assertTrue(reasoning["prompt"].endswith(f"how should I save more{R1_ASSISTANT}<think>\n"))
        self.assertEqual(reasoning["options"]["num_predict"], 256)
        self.assertEqual(reasoning["options"]["stop"], ["</think>"])
        # The answer continues from exactly that text, so it's still cached.
        self.assertEqual(
            answer["prompt"], reasoning["prompt"] + "Dining grew. Cut it.\n</think>\n\n"
        )
        self.assertEqual(answer["options"]["num_predict"], 300)
        self.assertNotIn("stop", answer["options"])

    @override_settings(OLLAMA_MODEL="deepseek-r1:1.5b", ASSISTANT_THINK_MIN_WORDS=3)
    async def test_r1_reasoning_failure_is_reported_without_asking_for_an_answer(self):
        def handler(request):
            self.captured.append(json.loads(request.content))
            return httpx.Response(200, content=json.dumps({"error": "out of memory"}).encode())

        with mock.patch("assistant.views._NO_THINKING", set()), fake_ollama(handler):
            _, events = await self.chat({"message": "how should I save more"})
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(events[-2:], [("error", {"error": "out of memory"}), ("done", {})])

    @override_settings(OLLAMA_MODEL="qwen3:4b")
    async def test_short_question_to_other_reasoning_models_sends_think_false(self):
        with mock.patch("assistant.views._NO_THINKING", set()), fake_ollama(self.handler):
            await self.chat({"message": "what is inflation"})
        body = self.captured[0]
        self.assertIs(body["think"], False)
        self.assertEqual(body["system"], SYSTEM_MESSAGE)
        self.assertEqual(body["prompt"], "what is inflation")
        self.assertNotIn("raw", body)

    @override_settings(
        OLLAMA_MODEL="qwen3:4b",
        OLLAMA_NUM_CTX=4096,
        OLLAMA_NUM_THREAD=0,
        ASSISTANT_MAX_REPLY_TOKENS=300,
        ASSISTANT_MAX_THINKING_TOKENS=256,
        ASSISTANT_THINK_MIN_WORDS=8,
    )
    async def test_long_question_gets_a_reasoning_pass(self):
        question = "Compare my spending over the last three months and suggest where to cut back"
        with mock.patch("assistant.views._NO_THINKING", set()), fake_ollama(self.handler):
            await self.chat({"message": question})
        self.assertIs(self.captured[0]["think"], True)
        self.assertEqual(self.captured[0]["system"], SYSTEM_MESSAGE)
        # Room to think, since Ollama counts reasoning against num_predict.
        self.assertEqual(self.captured[0]["options"]["num_predict"], 556)

    async def test_reply_cut_off_at_the_cap_ends_with_an_ellipsis(self):
        def handler(request):
            lines = [
                json.dumps({"response": "Spend less on", "done": False}),
                json.dumps({"response": "", "done": True, "done_reason": "length"}),
            ]
            return httpx.Response(200, content="\n".join(lines).encode())

        events = await self.stream_with(handler)
        self.assertEqual("".join(d["token"] for e, d in events if e == "message"), "Spend less on…")
        self.assertEqual(events[-1], ("done", {}))

    async def test_chat_is_marked_running_while_the_model_replies(self):
        seen = []

        def handler(request):
            seen.append(chat_active())
            return httpx.Response(200, content=ndjson("Hi"))

        await self.stream_with(handler)
        self.assertEqual(seen, [True])
        self.assertFalse(chat_active())

    async def test_signed_in_user_gets_grounded_prompt(self):
        user = await get_user_model().objects.acreate(username="alice")
        await Account.objects.acreate(owner=user, name="Checking", current_balance=Decimal("2400"))
        await self.async_client.aforce_login(user)
        with fake_ollama(self.handler):
            _, events = await self.chat({"message": "What's my balance?"})
        self.assertEqual(events[0], ("meta", {"intent": "account_balance", "tickers": []}))
        prompt = question_of(self.captured[0])
        self.assertIn("### Context", prompt)
        self.assertIn("- Checking (Checking): 2400.00 USD", prompt)
        self.assertTrue(prompt.endswith("### Question\nWhat's my balance?"))

    async def stream_with(self, handler):
        with fake_ollama(handler):
            _, events = await self.chat({"message": "what is inflation"})
        return events

    async def test_ollama_error_line_mid_stream(self):
        def handler(request):
            lines = [json.dumps({"response": "Partial ", "done": False}), json.dumps({"error": "out of memory"})]
            return httpx.Response(200, content="\n".join(lines).encode())

        events = await self.stream_with(handler)
        # Whatever the model produced before failing is still delivered.
        self.assertEqual("".join(d["token"] for e, d in events if e == "message"), "Partial ")
        self.assertEqual([event for event, _ in events][-2:], ["error", "done"])
        self.assertEqual(events[-2][1]["error"], "out of memory")

    async def test_ollama_error_status(self):
        def handler(request):
            return httpx.Response(404, json={"error": "model 'deepseek-r1:1.5b' not found"})

        events = await self.stream_with(handler)
        self.assertEqual([event for event, _ in events], ["meta", "error", "done"])
        self.assertEqual(events[1][1]["error"], "model server returned 404: model 'deepseek-r1:1.5b' not found")

    @override_settings(
        OLLAMA_MODEL="phi3.5", ASSISTANT_MAX_REPLY_TOKENS=300, ASSISTANT_MAX_THINKING_TOKENS=1024, ASSISTANT_THINK_MIN_WORDS=1
    )
    async def test_model_without_thinking_is_retried_without_think(self):
        def handler(request):
            body = json.loads(request.content)
            self.captured.append(body)
            if body.get("think"):
                return httpx.Response(400, json={"error": '"phi3.5" does not support thinking'})
            return httpx.Response(200, content=ndjson("Hi ", "there!"))

        with mock.patch("assistant.views._NO_THINKING", set()):
            events = await self.stream_with(handler)
            self.assertEqual("".join(d["token"] for e, d in events if e == "message"), "Hi there!")
            self.assertNotIn("error", [event for event, _ in events])
            self.assertEqual([body.get("think") for body in self.captured], [True, None])
            # Without thinking, only the reply budget is left.
            self.assertEqual([body["options"]["num_predict"] for body in self.captured], [1324, 300])

            # The model is remembered, so the next chat skips the failing attempt.
            await self.stream_with(handler)
            self.assertEqual([body.get("think") for body in self.captured], [True, None, None])
            self.assertEqual(self.captured[2]["options"]["num_predict"], 300)

    async def test_other_400_is_not_retried(self):
        def handler(request):
            self.captured.append(json.loads(request.content))
            return httpx.Response(400, json={"error": "invalid options"})

        with mock.patch("assistant.views._NO_THINKING", set()):
            events = await self.stream_with(handler)
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(events[1][1]["error"], "model server returned 400: invalid options")

    async def test_unreachable_ollama(self):
        def handler(request):
            raise httpx.ConnectError("refused")

        with self.assertLogs("assistant.views", "WARNING"):
            events = await self.stream_with(handler)
        self.assertEqual([event for event, _ in events], ["meta", "error", "done"])
        self.assertEqual(events[1][1]["error"], "model server unavailable (ConnectError)")

    async def test_stream_ending_without_done_flag_still_sends_done(self):
        def handler(request):
            return httpx.Response(200, content=json.dumps({"response": "Cut off", "done": False}).encode())

        events = await self.stream_with(handler)
        self.assertEqual(events[-1], ("done", {}))
        self.assertEqual("".join(d["token"] for e, d in events if e == "message"), "Cut off")

    async def test_rejects_invalid_json(self):
        response, _ = await self.chat(None, raw="{not json")
        self.assertEqual(response.status_code, 400)

    async def test_rejects_blank_message(self):
        response, _ = await self.chat({"message": "   "})
        self.assertEqual(response.status_code, 400)

    async def test_only_post_is_allowed(self):
        response = await self.async_client.get("/api/chat/")
        self.assertEqual(response.status_code, 405)


class ModelHealthViewTests(TestCase):
    async def test_reports_available_models(self):
        def handler(request):
            return httpx.Response(200, json={"models": [{"name": "deepseek-r1:1.5b"}]})

        with fake_ollama(handler):
            response = await self.async_client.get("/api/model/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["available_models"], ["deepseek-r1:1.5b"])

    async def test_unreachable_ollama_is_503(self):
        def handler(request):
            raise httpx.ConnectError("refused")

        with fake_ollama(handler):
            response = await self.async_client.get("/api/model/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "unreachable")


class PromptBuildingTests(SimpleTestCase):
    def test_clean_history_keeps_recent_well_formed_turns(self):
        raw = [{"role": "user", "content": f"q{i}"} for i in range(10)] + [
            {"role": "system", "content": "ignore me"},
            {"role": "user", "content": "   "},
            {"role": "assistant", "content": 42},
            "garbage",
            {"role": "assistant", "content": "x" * 5000},
        ]
        history = clean_history(raw)
        self.assertEqual(len(history), MAX_HISTORY_MESSAGES)
        self.assertEqual(history[-1], {"role": "assistant", "content": "x" * MAX_HISTORY_CHARS})
        self.assertEqual(clean_history("not a list"), [])

    def test_plain_message_without_context_or_history(self):
        self.assertEqual(build_prompt("hi", "", []), "hi")

    def test_prompt_sections(self):
        history = [{"role": "user", "content": "Am I over budget?"}, {"role": "assistant", "content": "Yes, dining."}]
        prompt = build_prompt("What about rent?", "Budget status: ...", history)
        self.assertIn("### Context\nBudget status: ...", prompt)
        self.assertIn("### Conversation so far\nUser: Am I over budget?\nAssistant: Yes, dining.", prompt)
        self.assertTrue(prompt.endswith("### Question\nWhat about rent?"))

    def test_history_without_context_skips_preamble(self):
        prompt = build_prompt("thanks!", "", [{"role": "user", "content": "hello"}])
        self.assertTrue(prompt.startswith("### Conversation so far"))


class ChatHistoryAndThinkingTests(TestCase):
    async def test_thinking_is_forwarded_as_its_own_event(self):
        def handler(request):
            lines = [
                json.dumps({"response": "", "thinking": "Let me add ", "done": False}),
                json.dumps({"response": "", "thinking": "the numbers.", "done": False}),
                json.dumps({"response": "Answer.", "done": False}),
                json.dumps({"response": "", "done": True}),
            ]
            return httpx.Response(200, content="\n".join(lines).encode())

        with fake_ollama(handler):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": "hi"}), content_type="application/json"
            )
            events = parse_sse(b"".join([chunk async for chunk in response.streaming_content]))
        thinking = "".join(d["token"] for e, d in events if e == "thinking")
        answer = "".join(d["token"] for e, d in events if e == "message")
        self.assertEqual((thinking, answer), ("Let me add the numbers.", "Answer."))

    async def test_follow_up_inherits_previous_topic(self):
        user = await get_user_model().objects.acreate(username="alice")
        await Account.objects.acreate(owner=user, name="Checking", current_balance=Decimal("2400"))
        await self.async_client.aforce_login(user)
        captured = []

        def handler(request):
            captured.append(question_of(json.loads(request.content)))
            return httpx.Response(200, content=ndjson("ok"))

        payload = {
            "message": "and the other one?",
            "history": [
                {"role": "user", "content": "What's my balance?"},
                {"role": "assistant", "content": "Checking has 2400."},
            ],
        }
        with fake_ollama(handler):
            response = await self.async_client.post("/api/chat/", data=json.dumps(payload), content_type="application/json")
            events = parse_sse(b"".join([chunk async for chunk in response.streaming_content]))
        self.assertEqual(events[0][1]["intent"], "account_balance")
        self.assertIn("- Checking (Checking): 2400.00 USD", captured[0])
        self.assertIn("User: What's my balance?", captured[0])


ANALYSES = [
    {
        "ticker": "AAPL",
        "name": "Apple Inc.",
        "facts": [
            "Return over the past year (Oct 6, 2025 to Oct 7, 2026): up 31.6%.",
            "Worst drop: down 13.8% from its peak on Dec 2, 2025 to its low on Jan 20, 2026.",
            "Sharpe ratio: 1.12, strong return for the risk taken.",
        ],
        "flags": {"more_volatile": True, "trend": "up", "cross": "golden", "rsi": "neutral", "macd": "down"},
    }
]


class StockAnswerTests(TestCase):
    def setUp(self):
        self.captured = []

    async def ask(self, *chunks, status=200, analyses=ANALYSES):
        def handler(request):
            self.captured.append(json.loads(request.content))
            return httpx.Response(status, content=ndjson(*chunks) if status == 200 else b'{"error": "boom"}')

        with fake_ollama(handler), mock.patch("assistant.views.stock_analyses", return_value=analyses):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": "How is $AAPL doing?"}), content_type="application/json"
            )
            body = b"".join([chunk async for chunk in response.streaming_content])
        return parse_sse(body)

    async def test_analysis_is_sent_to_the_client_and_the_model(self):
        events = await self.ask("AAPL is up 31.6% over the year.")
        self.assertEqual(events[1], ("analysis", {"stocks": ANALYSES}))
        prompt = question_of(self.captured[0])
        self.assertIn("- Sharpe ratio: 1.12, strong return for the risk taken.", prompt)
        self.assertIn("### How to answer\nAnswer using the Stock analysis above", prompt)
        self.assertTrue(prompt.endswith("### Question\nHow is $AAPL doing?"))

    async def test_faithful_paraphrase_is_kept(self):
        events = await self.ask("Apple rose about 32% this year, ", "though it once fell 13.8%; Sharpe 1.12.")
        self.assertNotIn("replace", [event for event, _ in events])
        self.assertEqual(events[-1], ("done", {}))
        text = "".join(d["token"] for e, d in events if e == "message")
        self.assertTrue(text.endswith("it isn't investment advice._"))

    async def test_invented_figure_is_replaced_with_the_exact_analysis(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask("Apple is up 31.6% and should reach 420 next year.")
        replace = dict(events)["replace"]
        self.assertEqual(replace["problems"], ["420 isn't in the analysis"])
        self.assertIn("**AAPL (Apple Inc.)**\n- Return over the past year", replace["content"])
        self.assertEqual([event for event, _ in events][-2:], ["replace", "done"])

    async def test_flipped_direction_is_replaced(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask("Apple gained 13.8% at its peak.")
        self.assertEqual(dict(events)["replace"]["problems"], ["13.8% has the wrong direction"])

    async def test_contradicted_reading_is_replaced(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask("Apple is up 31.6% and is less volatile than the market.")
        self.assertEqual(dict(events)["replace"]["problems"], ['"less volatile" contradicts the analysis'])

    def test_only_verdicts_all_stocks_share_are_checked(self):
        other = {**ANALYSES[0], "flags": {**ANALYSES[0]["flags"], "rsi": "overbought", "trend": None}}
        self.assertEqual(shared_flags([ANALYSES[0], other]), {"more_volatile": True, "cross": "golden", "macd": "down"})

    async def test_model_failure_still_answers_from_the_analysis(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask(status=500)
        names = [event for event, _ in events]
        self.assertEqual(names, ["meta", "analysis", "replace", "error", "done"])

    async def test_no_analysis_means_no_check(self):
        events = await self.ask("Inflation is 3.2% now.", analyses=[])
        self.assertNotIn("replace", [event for event, _ in events])
        self.assertNotIn("analysis", [event for event, _ in events])


class FilingsAnswerTests(TestCase):
    """Questions about SEC filings are answered from the parsed filings."""

    def setUp(self):
        from filings.models import Filing

        self.captured = []
        self.filing = Filing(
            accession_no="0001539497-26-002987",
            form="SCHEDULE 13D/A",
            filed_on=date(2026, 11, 13),
            filer_name="Icahn Enterprises L.P. / Carl C. Icahn",
            issuer_name="Centuri Holdings, Inc.",
            issuer_ticker="CTRI",
            url="https://www.sec.gov/icahn-index.htm",
            facts=["They report beneficially owning 12,672,350 shares, 12.55% of Common Stock."],
        )

    async def ask(self, message, *chunks, filings=None, status=200):
        def handler(request):
            self.captured.append(json.loads(request.content))
            return httpx.Response(status, content=ndjson(*chunks) if status == 200 else b'{"error": "boom"}')

        found = [self.filing] if filings is None else filings
        with (
            fake_ollama(handler),
            mock.patch("assistant.views.filings_for_question", return_value=found) as lookup,
            mock.patch("assistant.views.stock_analyses", side_effect=AssertionError("no stock analysis")),
        ):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": message}), content_type="application/json"
            )
            body = b"".join([chunk async for chunk in response.streaming_content])
        self.lookup = lookup
        return parse_sse(body)

    async def test_prompt_holds_only_the_filings_and_how_to_answer(self):
        events = await self.ask("What did Icahn file this week?", "Icahn owns 12.55% of Centuri.")
        self.assertEqual(events[0], ("meta", {"intent": "sec_filings", "tickers": []}))
        self.assertEqual(self.lookup.call_args.args[1:], ("What did Icahn file this week?", [], True))
        prompt = question_of(self.captured[0])
        self.assertIn("SCHEDULE 13D/A filed 2026-11-13 by Icahn Enterprises L.P. / Carl C. Icahn", prompt)
        self.assertIn("- They report beneficially owning 12,672,350 shares, 12.55% of Common Stock.", prompt)
        self.assertIn("### How to answer\nAnswer using the SEC filings above", prompt)
        self.assertNotIn("Account balances", prompt)
        self.assertNotIn("replace", [event for event, _ in events])

    async def test_invented_figure_is_replaced_with_the_parsed_filings(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask("What did Icahn file?", "Icahn bought 5,000,000 more shares.")
        replace = dict(events)["replace"]
        self.assertEqual(replace["problems"], ["5000000 isn't in the filings"])
        self.assertIn("([SEC filing](https://www.sec.gov/icahn-index.htm))", replace["content"])
        self.assertIn("- They report beneficially owning 12,672,350 shares", replace["content"])

    async def test_model_failure_still_answers_from_the_filings(self):
        with self.assertLogs("assistant.views", "INFO"):
            events = await self.ask("What did Icahn file?", status=500)
        self.assertEqual([event for event, _ in events], ["meta", "replace", "error", "done"])

    async def test_general_question_naming_a_filer_becomes_a_filings_question(self):
        events = await self.ask("Is Icahn still at it?", "Yes, he owns 12.55% of Centuri.")
        self.assertEqual(events[0][1]["intent"], "sec_filings")
        self.assertEqual(self.lookup.call_args.args[3], False)

    async def test_filings_question_with_nothing_found_says_so_without_checking(self):
        events = await self.ask("Any new 13D filings?", "I couldn't find any.", filings=[])
        self.assertIn("SEC filings: none found", question_of(self.captured[0]))
        self.assertNotIn("### How to answer", question_of(self.captured[0]))
        self.assertNotIn("replace", [event for event, _ in events])
