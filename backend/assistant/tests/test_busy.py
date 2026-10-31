from django.test import SimpleTestCase

from assistant.busy import chat_active, chat_in_progress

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
