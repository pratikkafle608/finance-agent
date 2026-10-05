import json
from contextlib import contextmanager
from decimal import Decimal
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from accounts.models import Account
from assistant.views import MAX_HISTORY_CHARS, MAX_HISTORY_MESSAGES, build_prompt, clean_history

_RealAsyncClient = httpx.AsyncClient


@contextmanager
def fake_ollama(handler):
    """Routes the views' outgoing httpx calls to `handler` instead of Ollama."""

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return _RealAsyncClient(*args, **kwargs)

    with mock.patch("assistant.views.httpx.AsyncClient", side_effect=client_factory):
        yield


def ndjson(*chunks):
    lines = [json.dumps({"response": chunk, "done": False}) for chunk in chunks]
    lines.append(json.dumps({"response": "", "done": True}))
    return "\n".join(lines).encode()


def parse_sse(body: bytes):
    events = []
    for block in body.decode().strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields.get("event", "message"), json.loads(fields["data"])))
    return events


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

    async def test_streams_meta_tokens_and_done_without_reasoning(self):
        with fake_ollama(self.handler):
            response, events = await self.chat({"message": "what is inflation"})
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertEqual(events[0], ("meta", {"intent": "general", "tickers": []}))
        self.assertEqual(events[-1], ("done", {}))
        text = "".join(data["token"] for event, data in events if event == "message")
        self.assertEqual(text, "Hi there!")

    async def test_anonymous_general_question_is_sent_unchanged(self):
        with fake_ollama(self.handler):
            await self.chat({"message": "what is inflation"})
        self.assertEqual(self.captured[0]["prompt"], "what is inflation")
        self.assertTrue(self.captured[0]["stream"])

    async def test_signed_in_user_gets_grounded_prompt(self):
        user = await get_user_model().objects.acreate(username="alice")
        await Account.objects.acreate(owner=user, name="Checking", current_balance=Decimal("2400"))
        await self.async_client.aforce_login(user)
        with fake_ollama(self.handler):
            _, events = await self.chat({"message": "What's my balance?"})
        self.assertEqual(events[0], ("meta", {"intent": "account_balance", "tickers": []}))
        prompt = self.captured[0]["prompt"]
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
            captured.append(json.loads(request.content)["prompt"])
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
