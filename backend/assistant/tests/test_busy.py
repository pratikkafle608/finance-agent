from django.test import SimpleTestCase

from assistant import busy
from assistant.busy import HOLD_KEY, chat_active, chat_in_progress, summaries_should_wait

from .fake_redis import fake_redis


class ChatInProgressTests(SimpleTestCase):
    async def test_chat_is_active_only_while_it_runs(self):
        with fake_redis():
            self.assertFalse(chat_active())
            async with chat_in_progress():
                self.assertTrue(chat_active())
                async with chat_in_progress():
                    self.assertTrue(chat_active())
                # The other chat is still running.
                self.assertTrue(chat_active())
            self.assertFalse(chat_active())

    async def test_summaries_also_wait_a_little_after_a_chat(self):
        with fake_redis():
            self.assertFalse(summaries_should_wait())
            async with chat_in_progress():
                self.assertTrue(summaries_should_wait())
            self.assertTrue(summaries_should_wait())
            self.assertTrue(0 < busy._client().ttl(HOLD_KEY) <= 120)
            busy._client().delete(HOLD_KEY)
            self.assertFalse(summaries_should_wait())

    async def test_marker_is_cleared_when_the_chat_fails(self):
        with fake_redis():
            with self.assertRaises(RuntimeError):
                async with chat_in_progress():
                    raise RuntimeError("model crashed")
            self.assertFalse(chat_active())

    async def test_redis_outage_does_not_block_chat(self):
        with fake_redis() as server:
            server.connected = False
            ran = False
            with self.assertLogs("assistant.busy", "WARNING"):
                async with chat_in_progress():
                    ran = True
                # Summaries carry on rather than wait forever.
                self.assertFalse(chat_active())
            self.assertTrue(ran)
