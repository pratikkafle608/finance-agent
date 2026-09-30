from unittest import mock

import httpx
from django.test import SimpleTestCase

from market.services import summarize
from market.services.summarize import (
    MAX_HEADLINE_CHARS,
    SummarizationUnavailable,
    clean_headline,
    summarize_news,
)


class CleanHeadlineTests(SimpleTestCase):
    def test_strips_labels_quotes_and_markdown(self):
        self.assertEqual(clean_headline('**Headline:** "Fed holds rates steady."'), "Fed holds rates steady.")
        self.assertEqual(clean_headline("Summary: Oil slides on supply glut"), "Oil slides on supply glut")

    def test_keeps_only_first_line(self):
        self.assertEqual(clean_headline("\n\nStocks rally.\nHere is why this matters..."), "Stocks rally.")

    def test_keeps_only_first_sentence(self):
        text = "Nvidia's buyback is the biggest since 2023. Investors are excited about more gains."
        self.assertEqual(clean_headline(text), "Nvidia's buyback is the biggest since 2023.")

    def test_abbreviations_do_not_end_the_sentence(self):
        text = "U.S. stocks slip as Apple Inc. shares fall; S&P 500 down 1.2% on yields."
        self.assertEqual(clean_headline(text), text)

    def test_caps_length_on_a_word_boundary(self):
        headline = clean_headline("word " * 100)
        self.assertLessEqual(len(headline), MAX_HEADLINE_CHARS)
        self.assertTrue(headline.endswith("word…"))

    def test_empty_output(self):
        self.assertEqual(clean_headline("  \n "), "")


def ollama_response(payload, status=200):
    request = httpx.Request("POST", "http://ollama:11434/api/generate")
    return httpx.Response(status, json=payload, request=request)


class SummarizeNewsTests(SimpleTestCase):
    @mock.patch.object(summarize.httpx, "post")
    def test_returns_cleaned_headline_without_reasoning(self, post):
        post.return_value = ollama_response({"response": "<think>long reasoning</think>\n\nApple unveils foldable phone."})
        self.assertEqual(summarize_news("Title", "Body"), "Apple unveils foldable phone.")
        prompt = post.call_args.kwargs["json"]["prompt"]
        self.assertIn("Title: Title", prompt)
        self.assertIn("Article: Body", prompt)

    @mock.patch.object(summarize.httpx, "post")
    def test_falls_back_to_title_when_body_is_empty(self, post):
        post.return_value = ollama_response({"response": "Headline."})
        summarize_news("Only a title", "")
        self.assertIn("Article: Only a title", post.call_args.kwargs["json"]["prompt"])

    @mock.patch.object(summarize.httpx, "post")
    def test_empty_model_output_returns_empty_string(self, post):
        post.return_value = ollama_response({"response": "<think>only reasoning</think>\n  "})
        self.assertEqual(summarize_news("Title", "Body"), "")

    @mock.patch.object(summarize.httpx, "post")
    def test_unreachable_ollama_raises_unavailable(self, post):
        post.side_effect = httpx.ConnectError("refused")
        with self.assertRaises(SummarizationUnavailable):
            summarize_news("Title", "Body")

    @mock.patch.object(summarize.httpx, "post")
    def test_ollama_error_status_raises_unavailable(self, post):
        post.return_value = ollama_response({"error": "model not found"}, status=404)
        with self.assertRaises(SummarizationUnavailable):
            summarize_news("Title", "Body")
