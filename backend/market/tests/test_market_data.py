from datetime import datetime, timezone
from unittest import mock

import httpx
from django.test import SimpleTestCase

from market.services import market_data
from market.services.market_data import fetch_article_text, fetch_news, fetch_quote, normalize_news_item


class FetchQuoteTests(SimpleTestCase):
    @mock.patch.object(market_data.yf, "Ticker")
    def test_computes_change_from_previous_close(self, ticker):
        ticker.return_value.fast_info = {"lastPrice": 110.0, "previousClose": 100.0, "currency": "USD"}
        quote = fetch_quote("AAPL")
        self.assertEqual(quote["price"], 110.0)
        self.assertAlmostEqual(quote["change"], 10.0)
        self.assertAlmostEqual(quote["change_percent"], 10.0)

    @mock.patch.object(market_data.yf, "Ticker")
    def test_missing_previous_close_leaves_change_empty(self, ticker):
        ticker.return_value.fast_info = {"lastPrice": 110.0}
        quote = fetch_quote("AAPL")
        self.assertIsNone(quote["change"])
        self.assertIsNone(quote["change_percent"])


class FetchNewsTests(SimpleTestCase):
    @mock.patch.object(market_data.yf, "Search")
    @mock.patch.object(market_data.yf, "Ticker")
    def test_uses_ticker_news_when_available(self, ticker, search):
        ticker.return_value.get_news.return_value = [{"id": 1}, {"id": 2}, {"id": 3}]
        self.assertEqual(fetch_news("AAPL", limit=2), [{"id": 1}, {"id": 2}])
        search.assert_not_called()

    @mock.patch.object(market_data.yf, "Search")
    @mock.patch.object(market_data.yf, "Ticker")
    def test_falls_back_to_search_keeping_related_stories(self, ticker, search):
        ticker.return_value.get_news.side_effect = RuntimeError("HTTP 500")
        search.return_value.news = [
            {"title": "Unrelated", "relatedTickers": ["MSFT"]},
            {"title": "About Apple", "relatedTickers": ["AAPL", "MSFT"]},
        ]
        with self.assertLogs("market.services.market_data", "WARNING"):
            self.assertEqual([n["title"] for n in fetch_news("aapl")], ["About Apple"])

    @mock.patch.object(market_data.yf, "Search")
    @mock.patch.object(market_data.yf, "Ticker")
    def test_returns_empty_list_when_both_sources_fail(self, ticker, search):
        ticker.return_value.get_news.return_value = []
        search.side_effect = RuntimeError("rate limited")
        with self.assertLogs("market.services.market_data", "WARNING"):
            self.assertEqual(fetch_news("AAPL"), [])


class NormalizeNewsItemTests(SimpleTestCase):
    def test_ticker_stream_shape(self):
        item = {
            "content": {
                "title": "Apple beats estimates",
                "summary": "Revenue rose.",
                "canonicalUrl": {"url": "https://example.com/a"},
                "provider": {"displayName": "Reuters"},
                "pubDate": "2026-09-29T12:00:00Z",
            }
        }
        self.assertEqual(
            normalize_news_item(item),
            {
                "title": "Apple beats estimates",
                "body": "Revenue rose.",
                "url": "https://example.com/a",
                "source": "Reuters",
                "published_at": datetime(2026, 9, 29, 12, tzinfo=timezone.utc),
            },
        )

    def test_search_shape(self):
        published = datetime(2026, 9, 29, 12, tzinfo=timezone.utc)
        item = {
            "title": "Headline",
            "link": "https://example.com/b",
            "publisher": "TheStreet",
            "providerPublishTime": int(published.timestamp()),
        }
        parsed = normalize_news_item(item)
        self.assertEqual((parsed["url"], parsed["source"], parsed["body"]), ("https://example.com/b", "TheStreet", ""))
        self.assertEqual(parsed["published_at"], published)

    def test_items_without_title_or_url_are_skipped(self):
        self.assertIsNone(normalize_news_item({"link": "https://example.com"}))
        self.assertIsNone(normalize_news_item({"title": "No link"}))


ARTICLE_HTML = """
<html><head><style>p { color: red }</style><script>var p = "<p>not text</p>";</script></head>
<body>
  <nav><p>Home News Finance</p></nav>
  <p class="lede">An S&amp;P 500 fund can feel like a broadly diversified way to own U.S. stocks, but tech now dominates.</p>
  <p>Yahoo Finance is not a broker-dealer or investment adviser and does not offer securities for sale here.</p>
  <p>Technology accounts for close to <b>40%</b> of the market-weighted index, a strategist estimates today.</p>
  <svg><path d="M0 0"/></svg>
</body></html>
"""


class FetchArticleTextTests(SimpleTestCase):
    def fake_get(self, status=200, text=ARTICLE_HTML):
        request = httpx.Request("GET", "https://example.com/article")
        return mock.patch.object(market_data.httpx, "get", return_value=httpx.Response(status, text=text, request=request))

    def test_extracts_body_paragraphs_without_boilerplate(self):
        with self.fake_get():
            text = fetch_article_text("https://example.com/article")
        self.assertEqual(
            text,
            "An S&P 500 fund can feel like a broadly diversified way to own U.S. stocks, but tech now dominates. "
            "Technology accounts for close to 40% of the market-weighted index, a strategist estimates today.",
        )

    def test_truncates_to_max_chars(self):
        with self.fake_get():
            self.assertEqual(len(fetch_article_text("https://example.com/article", max_chars=50)), 50)

    def test_http_error_returns_empty_string(self):
        with self.fake_get(status=403), self.assertLogs("market.services.market_data", "WARNING"):
            self.assertEqual(fetch_article_text("https://example.com/article"), "")


class FetchHistoryTests(SimpleTestCase):
    @mock.patch.object(market_data.yf, "Ticker")
    def test_returns_closes_oldest_first_skipping_gaps(self, ticker):
        import pandas as pd

        index = pd.to_datetime(["2026-09-01", "2026-09-02", "2026-09-03"]).tz_localize("UTC")
        ticker.return_value.history.return_value = pd.DataFrame({"Close": [100.123456, None, 101.5]}, index=index)
        points = market_data.fetch_history("AAPL", "1mo")
        ticker.return_value.history.assert_called_once_with(period="1mo", interval="1d")
        self.assertEqual(points, [
            {"t": "2026-09-01T00:00:00+00:00", "close": 100.1235},
            {"t": "2026-09-03T00:00:00+00:00", "close": 101.5},
        ])

    @mock.patch.object(market_data.yf, "Ticker")
    def test_failure_returns_empty_list(self, ticker):
        ticker.return_value.history.side_effect = RuntimeError("rate limited")
        with self.assertLogs("market.services.market_data", "WARNING"):
            self.assertEqual(market_data.fetch_history("AAPL", "5d"), [])
