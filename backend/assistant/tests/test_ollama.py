from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from assistant.ollama import async_client, model_fields, warm_up


@override_settings(
    OLLAMA_HOST="http://ollama:11434",
    OLLAMA_MODEL="deepseek-r1:1.5b",
    OLLAMA_NUM_CTX=4096,
    OLLAMA_NUM_THREAD=0,
    OLLAMA_USE_MLOCK=False,
    OLLAMA_KEEP_ALIVE=-1,
)
class OllamaTests(SimpleTestCase):
    def test_model_fields_share_context_size_and_keep_alive(self):
        self.assertEqual(
            model_fields(temperature=0.2),
            {"model": "deepseek-r1:1.5b", "keep_alive": -1, "options": {"num_ctx": 4096, "temperature": 0.2}},
        )

    @override_settings(OLLAMA_NUM_THREAD=4, OLLAMA_USE_MLOCK=True)
    def test_thread_count_and_memory_lock_are_sent_with_every_request(self):
        # Load settings: a request that left them out would reload the model.
        self.assertEqual(
            model_fields(num_predict=10)["options"],
            {"num_ctx": 4096, "num_thread": 4, "use_mlock": True, "num_predict": 10},
        )

    async def test_chats_share_one_client_per_event_loop(self):
        first, second = async_client(), async_client()
        self.assertIs(first, second)
        await first.aclose()
        # A closed client is replaced rather than reused.
        self.assertIsNot(async_client(), first)

    @mock.patch("assistant.ollama.httpx.post")
    def test_warm_up_loads_the_model_without_a_prompt(self, post):
        post.return_value = httpx.Response(200, json={"done": True}, request=httpx.Request("POST", "http://x"))
        self.assertTrue(warm_up())
        url, = post.call_args.args
        self.assertEqual(url, "http://ollama:11434/api/generate")
        self.assertEqual(post.call_args.kwargs["json"], model_fields())

    @mock.patch("assistant.ollama.httpx.post", side_effect=httpx.ConnectError("refused"))
    def test_warm_up_failure_is_logged_not_raised(self, _):
        with self.assertLogs("assistant.ollama", "WARNING"):
            self.assertFalse(warm_up())
