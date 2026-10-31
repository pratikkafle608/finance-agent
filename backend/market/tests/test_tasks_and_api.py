from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APITestCase

from market import tasks, views
from market.models import NewsItem, Symbol, WatchlistItem


class TaskTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("alice")
        self.watched = Symbol.objects.create(ticker="AAPL")
        self.broken = Symbol.objects.create(ticker="BRKN")
        Symbol.objects.create(ticker="UNWATCHED")
        WatchlistItem.objects.create(owner=user, symbol=self.watched)
        WatchlistItem.objects.create(owner=user, symbol=self.broken)
        # A second watcher must not cause a second refresh.
        WatchlistItem.objects.create(owner=get_user_model().objects.create_user("bob"), symbol=self.watched)

    @mock.patch.object(tasks.summarize_news_task, "delay")
    @mock.patch.object(tasks, "ingest_symbol")
    def test_refreshes_each_watched_symbol_once_and_survives_failures(self, ingest_symbol, delay):
        def fake_ingest(symbol):
            if symbol.ticker == "BRKN":
                raise RuntimeError("Yahoo hiccup")
            return {"quote": {}, "news_created": 2}

        ingest_symbol.side_effect = fake_ingest
        with self.assertLogs("market.tasks", "WARNING"):
            self.assertEqual(tasks.refresh_watchlist_symbols(), 2)
        self.assertEqual(sorted(call.args[0].ticker for call in ingest_symbol.call_args_list), ["AAPL", "BRKN"])
        delay.assert_called_once()

    @mock.patch.object(tasks.summarize_news_task, "delay")
    @mock.patch.object(tasks, "ingest_symbol", return_value={"quote": {}, "news_created": 0})
    def test_no_new_news_queues_no_summarization(self, _, delay):
        tasks.refresh_watchlist_symbols()
        tasks.refresh_symbol(self.watched.id)
        delay.assert_not_called()

    @mock.patch.object(tasks.summarize_news_task, "apply_async")
    def test_enqueue_reports_success_and_failure(self, delay):
        self.assertTrue(tasks.enqueue(tasks.summarize_news_task))
        delay.side_effect = ConnectionRefusedError("redis down")
        with self.assertLogs("market.tasks", "WARNING"):
            self.assertFalse(tasks.enqueue(tasks.summarize_news_task))

    @mock.patch.object(tasks.summarize_news_task, "apply_async")
    @mock.patch.object(tasks, "summarize_pending_news", side_effect=tasks.SummariesDeferred(2))
    def test_summaries_deferred_by_a_chat_are_requeued(self, _, apply_async):
        self.assertEqual(tasks.summarize_news_task(limit=5), 2)
        apply_async.assert_called_once_with(kwargs={"limit": 5}, countdown=tasks.CHAT_DEFER_SECONDS)

    @mock.patch.object(tasks.summarize_news_task, "delay")
    @mock.patch.object(tasks, "ingest_symbol", return_value={"quote": {}, "news_created": 3})
    def test_refresh_symbol_queues_summarization(self, _, delay):
        self.assertEqual(tasks.refresh_symbol(self.watched.id), {"ticker": "AAPL", "news_created": 3})
        delay.assert_called_once()


@mock.patch.object(views.refresh_symbol, "apply_async")
class WatchlistApiTests(APITestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice")
        self.bob = get_user_model().objects.create_user("bob")
        self.aapl = Symbol.objects.create(ticker="AAPL", name="Apple Inc.")
        WatchlistItem.objects.create(owner=self.bob, symbol=self.aapl)
        self.client.force_authenticate(self.alice)

    def test_requires_authentication(self, _):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/market/watchlist/").status_code, 403)

    def test_lists_only_own_items(self, _):
        self.assertEqual(self.client.get("/api/market/watchlist/").json(), [])

    def test_add_by_symbol_id_queues_refresh(self, delay):
        response = self.client.post("/api/market/watchlist/", {"symbol_id": self.aapl.id}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["symbol"]["ticker"], "AAPL")
        delay.assert_called_once_with(args=(self.aapl.id,), retry=False)

    def test_add_by_ticker_creates_symbol(self, delay):
        def fake_lookup(ticker):
            return Symbol.objects.create(ticker=ticker.upper(), name="Microsoft Corporation")

        with mock.patch("market.serializers.get_or_create_symbol", side_effect=fake_lookup) as lookup:
            response = self.client.post("/api/market/watchlist/", {"ticker": "msft"}, format="json")
        self.assertEqual(response.status_code, 201, response.json())
        lookup.assert_called_once_with("msft")
        self.assertTrue(WatchlistItem.objects.filter(owner=self.alice, symbol__ticker="MSFT").exists())

    def test_broker_outage_still_saves_and_returns_201(self, delay):
        delay.side_effect = ConnectionRefusedError("redis down")
        with self.assertLogs("market.tasks", "WARNING") as logs:
            response = self.client.post("/api/market/watchlist/", {"symbol_id": self.aapl.id}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(WatchlistItem.objects.filter(owner=self.alice, symbol=self.aapl).exists())
        self.assertIn("could not queue market.tasks.refresh_symbol", logs.output[0])

    def test_unknown_ticker_is_rejected(self, delay):
        with mock.patch("market.serializers.get_or_create_symbol", return_value=None):
            response = self.client.post("/api/market/watchlist/", {"ticker": "zzzzqx"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"ticker": ["Unknown ticker 'ZZZZQX'."]})
        delay.assert_not_called()

    def test_duplicate_is_rejected(self, _):
        self.client.post("/api/market/watchlist/", {"symbol_id": self.aapl.id}, format="json")
        response = self.client.post("/api/market/watchlist/", {"symbol_id": self.aapl.id}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(WatchlistItem.objects.filter(owner=self.alice).count(), 1)

    def test_requires_ticker_or_symbol_id(self, _):
        self.assertEqual(self.client.post("/api/market/watchlist/", {}, format="json").status_code, 400)

    def test_notes_can_be_updated(self, _):
        item = WatchlistItem.objects.create(owner=self.alice, symbol=self.aapl)
        response = self.client.patch(f"/api/market/watchlist/{item.id}/", {"notes": "long term"}, format="json")
        self.assertEqual(response.status_code, 200, response.json())
        item.refresh_from_db()
        self.assertEqual(item.notes, "long term")

    def test_symbol_news_endpoint(self, _):
        NewsItem.objects.create(symbol=self.aapl, title="Title", url="https://example.com/a", summary="Header.")
        response = self.client.get(f"/api/market/symbols/{self.aapl.id}/news/")
        self.assertEqual([(n["title"], n["summary"]) for n in response.json()], [("Title", "Header.")])

    @mock.patch.object(views.summarize_news_task, "apply_async")
    @mock.patch.object(views, "ingest_symbol", return_value={"quote": {"price": 1.0}, "news_created": 2})
    def test_symbol_refresh_queues_summarization(self, ingest_symbol, summarize_delay, _):
        response = self.client.post(f"/api/market/symbols/{self.aapl.id}/refresh/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["news_created"], 2)
        summarize_delay.assert_called_once()


class SymbolHistoryApiTests(APITestCase):
    def setUp(self):
        self.symbol = Symbol.objects.create(ticker="AAPL")
        self.client.force_authenticate(get_user_model().objects.create_user("alice"))

    @mock.patch.object(views, "fetch_history", return_value=[{"t": "2026-09-01T00:00:00+00:00", "close": 1.0}])
    def test_history(self, fetch_history):
        response = self.client.get(f"/api/market/symbols/{self.symbol.id}/history/?range=6mo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["points"], [{"t": "2026-09-01T00:00:00+00:00", "close": 1.0}])
        fetch_history.assert_called_once_with("AAPL", "6mo")

    def test_invalid_range(self):
        response = self.client.get(f"/api/market/symbols/{self.symbol.id}/history/?range=10y")
        self.assertEqual(response.status_code, 400)
