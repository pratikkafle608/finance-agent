from datetime import datetime, timezone
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from market.models import NewsItem, Symbol
from market.services import ingest
from market.services.ingest import (
    MAX_SUMMARY_ATTEMPTS,
    SummariesDeferred,
    get_or_create_symbol,
    ingest_symbol,
    refresh_quote,
    summarize_news_item,
    summarize_pending_news,
)
from market.services.summarize import SummarizationUnavailable

QUOTE = {"price": 110.123456, "previous_close": 100.0, "change": 10.123456, "change_percent": 10.123456, "currency": "USD"}


def raw_news(n):
    return {"title": f"Story {n}", "link": f"https://example.com/{n}", "publisher": "Wire", "providerPublishTime": 1790000000 + n}


class GetOrCreateSymbolTests(TestCase):
    @mock.patch.object(ingest, "fetch_profile")
    def test_returns_existing_symbol_without_calling_yahoo(self, fetch_profile):
        existing = Symbol.objects.create(ticker="AAPL")
        self.assertEqual(get_or_create_symbol(" aapl "), existing)
        fetch_profile.assert_not_called()

    @mock.patch.object(ingest, "fetch_profile")
    def test_creates_symbol_from_profile(self, fetch_profile):
        fetch_profile.return_value = {"name": "SPDR S&P 500 ETF", "quote_type": "ETF", "currency": "USD"}
        symbol = get_or_create_symbol("spy")
        self.assertEqual((symbol.ticker, symbol.name, symbol.asset_type), ("SPY", "SPDR S&P 500 ETF", Symbol.AssetType.ETF))

    @mock.patch.object(ingest, "fetch_profile", return_value={"name": "Bitcoin USD", "quote_type": "CRYPTOCURRENCY", "currency": "USD"})
    def test_maps_crypto_asset_type(self, _):
        self.assertEqual(get_or_create_symbol("BTC-USD").asset_type, Symbol.AssetType.CRYPTO)

    @mock.patch.object(ingest, "fetch_profile", return_value=None)
    def test_unknown_ticker_returns_none(self, _):
        self.assertIsNone(get_or_create_symbol("ZZZZQX"))
        self.assertFalse(Symbol.objects.exists())


class RefreshQuoteTests(TestCase):
    @mock.patch.object(ingest, "fetch_quote", return_value=QUOTE)
    def test_stores_rounded_quote(self, _):
        symbol = Symbol.objects.create(ticker="AAPL")
        refresh_quote(symbol)
        symbol.refresh_from_db()
        self.assertEqual(symbol.last_price, Decimal("110.1235"))
        self.assertEqual(symbol.last_price_change_percent, Decimal("10.1235"))
        self.assertIsNotNone(symbol.last_quote_at)

    @mock.patch.object(ingest, "fetch_quote", return_value={"price": None, "change": None, "change_percent": None})
    def test_missing_price_leaves_symbol_untouched(self, _):
        symbol = Symbol.objects.create(ticker="AAPL", last_price=Decimal("5"))
        refresh_quote(symbol)
        symbol.refresh_from_db()
        self.assertEqual(symbol.last_price, Decimal("5"))
        self.assertIsNone(symbol.last_quote_at)


@mock.patch.object(ingest, "fetch_quote", return_value=QUOTE)
class IngestSymbolTests(TestCase):
    def setUp(self):
        self.symbol = Symbol.objects.create(ticker="AAPL")

    def test_stores_new_items_unsummarized(self, _):
        with mock.patch.object(ingest, "fetch_news", return_value=[raw_news(1), raw_news(2)]):
            result = ingest_symbol(self.symbol)
        self.assertEqual(result["news_created"], 2)
        item = NewsItem.objects.get(url="https://example.com/1")
        self.assertEqual((item.title, item.source, item.summary), ("Story 1", "Wire", ""))
        self.assertEqual(item.published_at, datetime.fromtimestamp(1790000001, tz=timezone.utc))

    def test_existing_items_are_not_duplicated(self, _):
        with mock.patch.object(ingest, "fetch_news", return_value=[raw_news(1)]):
            ingest_symbol(self.symbol)
        with mock.patch.object(ingest, "fetch_news", return_value=[raw_news(1), raw_news(2)]):
            self.assertEqual(ingest_symbol(self.symbol)["news_created"], 1)
        self.assertEqual(NewsItem.objects.count(), 2)

    def test_malformed_items_are_skipped(self, _):
        with mock.patch.object(ingest, "fetch_news", return_value=[{"title": "no link"}, raw_news(1)]):
            self.assertEqual(ingest_symbol(self.symbol)["news_created"], 1)


class SummarizeTests(TestCase):
    def setUp(self):
        symbol = Symbol.objects.create(ticker="AAPL")
        self.older = NewsItem.objects.create(
            symbol=symbol, title="Older", url="https://example.com/old",
            published_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        )
        self.newer = NewsItem.objects.create(
            symbol=symbol, title="Newer", url="https://example.com/new",
            published_at=datetime(2026, 9, 2, tzinfo=timezone.utc),
        )
        NewsItem.objects.create(symbol=symbol, title="Done", url="https://example.com/done", summary="Already summarized.")
        should_wait = mock.patch.object(ingest, "summaries_should_wait", return_value=False)
        self.should_wait = should_wait.start()
        self.addCleanup(should_wait.stop)

    @mock.patch.object(ingest, "summarize_news", return_value="One-line header.")
    @mock.patch.object(ingest, "fetch_article_text", return_value="Full article body")
    def test_summarizes_item_from_article_text(self, fetch_article_text, summarize_news):
        self.assertTrue(summarize_news_item(self.older))
        fetch_article_text.assert_called_once_with("https://example.com/old")
        summarize_news.assert_called_once_with("Older", "Full article body")
        self.older.refresh_from_db()
        self.assertEqual(self.older.summary, "One-line header.")

    @mock.patch.object(ingest, "summarize_news", return_value="")
    @mock.patch.object(ingest, "fetch_article_text", return_value="")
    def test_failed_summary_stays_pending_and_counts_an_attempt(self, *_):
        self.assertFalse(summarize_news_item(self.older))
        self.older.refresh_from_db()
        self.assertEqual((self.older.summary, self.older.summary_attempts), ("", 1))

    @mock.patch.object(ingest, "summarize_news", return_value="")
    @mock.patch.object(ingest, "fetch_article_text", return_value="")
    def test_items_stop_being_retried_after_max_attempts(self, _, summarize_news):
        for _attempt in range(MAX_SUMMARY_ATTEMPTS):
            summarize_pending_news()
        self.assertEqual(summarize_news.call_count, 2 * MAX_SUMMARY_ATTEMPTS)
        summarize_news.reset_mock()
        self.assertEqual(summarize_pending_news(), 0)
        summarize_news.assert_not_called()

    @mock.patch.object(ingest, "summarize_news", side_effect=SummarizationUnavailable("refused"))
    @mock.patch.object(ingest, "fetch_article_text", return_value="")
    def test_ollama_outage_pauses_batch_without_burning_attempts(self, _, summarize_news):
        with self.assertLogs("market.services.ingest", "WARNING"):
            self.assertEqual(summarize_pending_news(), 0)
        summarize_news.assert_called_once()
        self.assertEqual(
            list(NewsItem.objects.filter(summary="").values_list("summary_attempts", flat=True)), [0, 0]
        )

    @mock.patch.object(ingest, "summarize_news", return_value="Header.")
    @mock.patch.object(ingest, "fetch_article_text", return_value="")
    def test_pending_newest_first_and_limited(self, _, summarize_news):
        self.assertEqual(summarize_pending_news(limit=1), 1)
        summarize_news.assert_called_once_with("Newer", "")
        self.assertEqual(NewsItem.objects.filter(summary="").get(), self.older)

    @mock.patch.object(ingest, "summarize_news", return_value="Header.")
    @mock.patch.object(ingest, "fetch_article_text", return_value="")
    def test_defers_remaining_items_once_a_chat_starts(self, _, summarize_news):
        # A chat starts after the first summary.
        self.should_wait.side_effect = [False, True]
        with self.assertRaises(SummariesDeferred) as deferred:
            summarize_pending_news()
        self.assertEqual(deferred.exception.summarized, 1)
        summarize_news.assert_called_once_with("Newer", "")
        # The deferred item keeps all its attempts.
        self.older.refresh_from_db()
        self.assertEqual((self.older.summary, self.older.summary_attempts), ("", 0))
