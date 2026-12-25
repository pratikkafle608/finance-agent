"""Saved answers (answer_cache) and priming: fast, but never at the cost of
answering from old data or changing what the model is asked."""

import json
from datetime import date
from decimal import Decimal
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from accounts.models import Account
from assistant import busy
from assistant.answer_cache import stands_alone
from assistant.context import build_context, opening_context
from assistant.intent import classify_intent
from assistant.ollama import model_fields
from assistant.prime import prime
from assistant.views import build_prompt, prompt_opening
from budget.models import Transaction

from .fake_redis import fake_redis
from .test_views import ANALYSES, fake_ollama, ndjson, parse_sse


class StandsAloneTests(SimpleTestCase):
    def test_only_self_contained_lookups(self):
        cases = {
            "How much did I spend on dining this month?": True,
            "What's my balance?": True,
            "And how much did I spend on rent?": False,
            "How much did I spend on that?": False,
            "What about my budget?": False,
            "Should I save for a car?": False,  # advice may depend on the chat
            "what is inflation": False,
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertIs(stands_alone(message, classify_intent(message)), expected)


class SavedAnswerTests(TestCase):
    def setUp(self):
        self.enterContext(fake_redis())
        self.calls = 0
        self.lines = [
            {"thinking": "Sum it.", "response": ""}, {"response": "You have 2400."}, {"response": "", "done": True},
        ]  # fmt: skip
        self.user = get_user_model().objects.create_user("alice")
        self.account = Account.objects.create(owner=self.user, name="Checking", current_balance=Decimal("2400"))

        self.async_client.force_login(self.user)

    def handler(self, request):
        self.calls += 1
        return httpx.Response(200, content="\n".join(json.dumps(line) for line in self.lines).encode())

    async def ask(self, message="Is my balance healthy?", **payload):
        with fake_ollama(self.handler):
            response = await self.async_client.post(
                "/api/chat/", data=json.dumps({"message": message, **payload}), content_type="application/json"
            )
            return parse_sse(b"".join([chunk async for chunk in response.streaming_content]))

    async def test_repeat_is_answered_without_the_model(self):
        first = await self.ask()
        again = await self.ask("  is my BALANCE healthy ")
        self.assertEqual(self.calls, 1)
        self.assertNotIn("cached", first[0][1])
        self.assertIs(again[0][1]["cached"], True)
        # Same reasoning, answer and ending.
        for kind in ("thinking", "message"):
            self.assertEqual(*("".join(d["token"] for e, d in events if e == kind) for events in (first, again)))
        self.assertEqual(again[-1], ("done", {}))

    async def test_changed_data_is_asked_again(self):
        await self.ask()
        await Account.objects.filter(pk=self.account.pk).aupdate(current_balance=Decimal("10"))
        await self.ask()
        self.assertEqual(self.calls, 2)
        await Transaction.objects.acreate(
            account=self.account, date=date(2026, 9, 3), description="CHIPOTLE", amount=Decimal("-14.23")
        )
        await self.ask()
        self.assertEqual(self.calls, 3)

    async def test_users_never_share_answers(self):
        await self.ask()
        other = await get_user_model().objects.acreate(username="bob")
        await Account.objects.acreate(owner=other, name="Checking", current_balance=Decimal("2400"))
        await self.async_client.aforce_login(other)
        await self.ask()
        self.assertEqual(self.calls, 2)

    async def test_ask_again_skips_and_renews_the_saved_answer(self):
        await self.ask()
        self.lines[1] = {"response": "Better answer."}
        await self.ask(fresh=True)
        self.assertEqual(self.calls, 2)
        self.assertIn(("message", {"token": "Better answer."}), await self.ask())
        self.assertEqual(self.calls, 2)

    async def test_history_only_matters_when_the_question_leans_on_it(self):
        talk = [{"role": "user", "content": "What's my balance?"}, {"role": "assistant", "content": "2400."}]
        await self.ask()
        await self.ask(history=talk)
        self.assertEqual(self.calls, 1)
        await self.ask("Should I save more?")
        await self.ask("Should I save more?", history=talk)
        self.assertEqual(self.calls, 3)

    async def test_model_and_settings_are_part_of_the_key(self):
        await self.ask()
        with override_settings(OLLAMA_MODEL="other:1b"):
            await self.ask()
        with override_settings(ASSISTANT_MAX_REPLY_TOKENS=50):
            await self.ask()
        self.assertEqual(self.calls, 3)

    async def test_next_day_is_asked_again(self):
        await self.ask()
        with mock.patch("assistant.answer_cache.date") as fake_date:
            fake_date.today.return_value = date(2030, 1, 1)
            await self.ask()
        self.assertEqual(self.calls, 2)

    async def test_incomplete_answers_are_not_saved(self):
        for last in [
            {"error": "out of memory"}, {"response": "", "done": True, "done_reason": "length"}, {"response": " and"},
        ]:  # fmt: skip
            with self.subTest(last=last):
                self.calls = 0
                self.lines[-1] = last
                await self.ask()
                await self.ask()
                self.assertEqual(self.calls, 2)

    @override_settings(ASSISTANT_ANSWER_CACHE_SECONDS=0)
    async def test_can_be_turned_off(self):
        await self.ask()
        await self.ask()
        self.assertEqual(self.calls, 2)

    async def test_corrected_stock_answer_repeats_as_corrected(self):
        self.lines = [{"response": "Apple should reach 420."}, {"response": "", "done": True}]
        with mock.patch("assistant.views.stock_analyses", return_value=ANALYSES):
            with self.assertLogs("assistant.views", "INFO"):
                first = await self.ask("How is $AAPL doing?")
            again = await self.ask("How is $AAPL doing?")
        self.assertEqual(self.calls, 1)
        self.assertEqual(dict(again)["replace"], dict(first)["replace"])
        self.assertNotIn("message", dict(again))  # the wrong wording isn't shown again

    async def test_faithful_stock_answer_keeps_its_disclaimer(self):
        self.lines = [{"response": "AAPL is up 31.6% over the year."}, {"response": "", "done": True}]
        with mock.patch("assistant.views.stock_analyses", return_value=ANALYSES):
            texts = [
                "".join(d["token"] for e, d in await self.ask("How is $AAPL doing?") if e == "message") for _ in range(2)
            ]
        self.assertEqual(self.calls, 1)
        self.assertEqual(texts[0], texts[1])
        self.assertIn("investment advice", texts[1])


class RedisDownTests(TestCase):
    async def test_chat_still_answers(self):
        with fake_redis() as server:
            server.connected = False
            with fake_ollama(lambda request: httpx.Response(200, content=ndjson("Hi"))), self.assertLogs(level="WARNING"):
                response = await self.async_client.post(
                    "/api/chat/", data=json.dumps({"message": "hi"}), content_type="application/json"
                )
                events = parse_sse(b"".join([chunk async for chunk in response.streaming_content]))
        self.assertEqual(events[1:], [("message", {"token": "Hi"}), ("done", {})])


class PrimeTests(TestCase):
    def setUp(self):
        self.enterContext(fake_redis())
        self.user = get_user_model().objects.create_user("alice")
        account = Account.objects.create(owner=self.user, name="Checking", current_balance=Decimal("2400"))
        for day in range(1, 29):
            Transaction.objects.create(
                account=account, date=date(2026, 9, day), description="CHIPOTLE", amount=Decimal("-14.23")
            )
        self.post = self.enterContext(mock.patch("assistant.prime.httpx.post"))

    def test_every_finance_prompt_starts_with_what_was_primed(self):
        opening = prompt_opening(opening_context(self.user))
        for rows in (10, 100):  # with and without every row in the prompt
            for question in ["How much did I spend at Chipotle in September?", "What's my balance?", "Should I save?"]:
                with self.subTest(rows=rows, question=question), override_settings(ASSISTANT_FULL_DATA_ROWS=rows):
                    context = build_context(self.user, classify_intent(question), [], question)
                    self.assertTrue(build_prompt(question, context, []).startswith(opening))

    def test_primes_once_a_minute_with_the_chat_settings(self):
        self.assertTrue(prime(self.user))
        self.assertFalse(prime(self.user))
        self.assertEqual(self.post.call_count, 1)
        self.assertTrue(busy.summaries_should_wait())
        body = self.post.call_args.kwargs["json"]
        self.assertEqual(body["prompt"], prompt_opening(opening_context(self.user)))
        self.assertEqual(body["options"], model_fields(num_predict=1)["options"])

    def test_never_makes_a_running_chat_wait(self):
        busy._client().set(f"{busy.KEY_PREFIX}abc", 1)
        self.assertFalse(prime(self.user))
        self.post.assert_not_called()

    def test_unreachable_ollama_is_only_logged(self):
        self.post.side_effect = httpx.ConnectError("refused")
        with self.assertLogs("assistant.prime", "WARNING"):
            self.assertFalse(prime(self.user))

    async def test_endpoint_queues_for_signed_in_users_only(self):
        with mock.patch("assistant.views.enqueue", return_value=True) as enqueue:
            response = await self.async_client.post("/api/chat/prime/")
            self.assertEqual(json.loads(response.content), {"queued": False})
            enqueue.assert_not_called()
            await self.async_client.aforce_login(self.user)
            response = await self.async_client.post("/api/chat/prime/")
            self.assertEqual(json.loads(response.content), {"queued": True})
            self.assertEqual(enqueue.call_args.args[1], self.user.pk)


class ThreadSettingTests(SimpleTestCase):
    def test_threads_are_only_sent_when_set(self):
        with override_settings(OLLAMA_NUM_THREAD=0):
            self.assertNotIn("num_thread", model_fields()["options"])
        with override_settings(OLLAMA_NUM_THREAD=8):
            self.assertEqual(model_fields()["options"]["num_thread"], 8)
