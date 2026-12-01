import asyncio
import json
from datetime import date
from decimal import Decimal
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from accounts.models import Account
from assistant import busy
from assistant.context import build_context
from assistant.intent import classify_intent
from assistant.ollama import R1_USER
from assistant.prime import PRIMING_KEY, chat_prefix, prime
from assistant.views import SYSTEM_MESSAGE, build_prompt
from budget.models import Transaction

from .fake_redis import fake_redis


def ok_response(*args, **kwargs):
    return httpx.Response(200, json={"done": True}, request=httpx.Request("POST", "http://x"))


@override_settings(OLLAMA_HOST="http://ollama:11434", OLLAMA_MODEL="deepseek-r1:1.5b", OLLAMA_NUM_CTX=4096,
                   OLLAMA_NUM_THREAD=0, OLLAMA_USE_MLOCK=False, OLLAMA_KEEP_ALIVE=-1)
class PrimeTests(TestCase):
    def setUp(self):
        self.redis = self.enterContext(fake_redis())
        self.user = get_user_model().objects.create_user("alice")
        account = Account.objects.create(owner=self.user, name="Checking", current_balance=Decimal("2400"))
        for day, desc, amount in [(3, "CHIPOTLE", "-14.23"), (5, "WALMART", "-40.00"), (9, "PAYROLL", "1500.00")]:
            Transaction.objects.create(
                account=account, date=date(2026, 9, day), description=desc, amount=Decimal(amount)
            )

    def chat_prompt(self, question, previous=""):
        context = build_context(self.user, classify_intent(question, []), [], question, previous, [], [])
        return build_prompt(question, context, [])

    def test_every_finance_question_starts_with_the_primed_prefix(self):
        prefix = chat_prefix(self.user)
        for question in ["How much did I spend on dining in September?", "What's my balance?", "Am I saving enough?"]:
            self.assertTrue(self.chat_prompt(question).startswith(prefix), question)
        # And there is more than the prefix: the question's own rows come after it.
        self.assertGreater(len(self.chat_prompt("How much did I spend at Chipotle?")), len(prefix))

    @mock.patch("assistant.prime.httpx.post", side_effect=ok_response)
    def test_r1_is_primed_raw_up_to_where_every_chat_continues(self, post):
        self.assertTrue(prime(self.user))
        body = post.call_args.kwargs["json"]
        self.assertIs(body["raw"], True)
        self.assertEqual(body["prompt"], f"{SYSTEM_MESSAGE}{R1_USER}{chat_prefix(self.user)}")
        self.assertEqual(body["options"], {"num_ctx": 4096, "num_predict": 1})
        self.assertEqual(body["keep_alive"], -1)

    @override_settings(OLLAMA_MODEL="qwen3:4b")
    @mock.patch("assistant.prime.httpx.post", side_effect=ok_response)
    def test_other_models_are_primed_through_their_template(self, post):
        self.assertTrue(prime(self.user))
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["system"], body["prompt"]), (SYSTEM_MESSAGE, chat_prefix(self.user)))
        self.assertNotIn("raw", body)

    @mock.patch("assistant.prime.httpx.post", side_effect=ok_response)
    def test_same_prefix_is_not_primed_twice_until_the_data_changes(self, post):
        self.assertTrue(prime(self.user))
        self.assertFalse(prime(self.user))
        self.assertEqual(post.call_count, 1)
        Account.objects.filter(owner=self.user).update(current_balance=Decimal("10"))
        self.assertTrue(prime(self.user))
        self.assertEqual(post.call_count, 2)

    def test_priming_is_marked_so_summaries_and_chats_wait(self):
        seen = []

        def post(*args, **kwargs):
            seen.append(busy.chat_active())
            return ok_response()

        with mock.patch("assistant.prime.httpx.post", side_effect=post):
            prime(self.user)
        self.assertEqual(seen, [True])
        self.assertFalse(busy.chat_active())

    @mock.patch("assistant.prime.httpx.post", side_effect=httpx.ConnectError("refused"))
    def test_unreachable_ollama_is_logged_and_retried_next_time(self, post):
        with self.assertLogs("assistant.prime", "WARNING"):
            self.assertFalse(prime(self.user))
        self.assertFalse(busy.chat_active())
        with self.assertLogs("assistant.prime", "WARNING"):
            prime(self.user)
        self.assertEqual(post.call_count, 2)


class WaitForPrimingTests(TestCase):
    def setUp(self):
        self.enterContext(fake_redis())

    async def test_returns_once_priming_finishes(self):
        client = busy._async_client()
        key = PRIMING_KEY.format(user_id=7)
        await client.set(key, 1)

        async def finish():
            await asyncio.sleep(0.15)
            await client.delete(key)

        finisher = asyncio.create_task(finish())
        await asyncio.wait_for(busy.wait_for_priming(7, poll=0.05), timeout=2)
        await finisher
        self.assertFalse(await client.exists(key))

    async def test_gives_up_after_the_timeout(self):
        client = busy._async_client()
        await client.set(PRIMING_KEY.format(user_id=7), 1)
        await asyncio.wait_for(busy.wait_for_priming(7, timeout=0.1, poll=0.05), timeout=2)

    async def test_nothing_to_wait_for(self):
        await asyncio.wait_for(busy.wait_for_priming(8), timeout=1)


class PrimeViewTests(TestCase):
    async def test_anonymous_users_are_not_primed(self):
        with mock.patch("assistant.views.enqueue") as enqueue:
            response = await self.async_client.post("/api/chat/prime/")
        self.assertEqual(json.loads(response.content), {"primed": False})
        enqueue.assert_not_called()

    async def test_signed_in_user_is_primed_in_the_background(self):
        user = await get_user_model().objects.acreate(username="bob")
        await self.async_client.aforce_login(user)
        with mock.patch("assistant.views.enqueue", return_value=True) as enqueue:
            response = await self.async_client.post("/api/chat/prime/")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(enqueue.call_args.args[1], user.pk)

    async def test_only_post_is_allowed(self):
        response = await self.async_client.get("/api/chat/prime/")
        self.assertEqual(response.status_code, 405)
