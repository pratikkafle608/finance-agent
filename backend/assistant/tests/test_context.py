from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from accounts.models import Account
from assistant import context
from assistant.context import build_context
from assistant.intent import (
    ACCOUNT_BALANCE,
    BUDGET_STATUS,
    FINANCIAL_ADVICE,
    GENERAL,
    MARKET,
    SPENDING_SUMMARY,
    TRANSACTION_SEARCH,
)
from budget.models import Budget, Category, Transaction
from market.models import NewsItem, Symbol, WatchlistItem


class FinancialContextTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.month = date.today().replace(day=1)
        checking = Account.objects.create(owner=self.user, name="Checking", current_balance=Decimal("2400"))
        Account.objects.create(owner=self.user, name="Old card", current_balance=0, is_active=False)
        dining = Category.objects.create(owner=self.user, name="Dining")
        rent = Category.objects.create(owner=self.user, name="Rent")
        Budget.objects.create(owner=self.user, category=dining, month=self.month, amount=Decimal("200"))
        Budget.objects.create(owner=self.user, category=rent, month=self.month, amount=Decimal("1600"))
        for description, amount, category in [
            ("Paycheck", "3200", None),
            ("Rent", "-1500", rent),
            ("Restaurants", "-340", dining),
            ("Mystery charge", "-10", None),
        ]:
            Transaction.objects.create(
                account=checking, date=self.month, description=description, amount=Decimal(amount), category=category
            )
        # Last month's spending must not count toward this month.
        Transaction.objects.create(
            account=checking, date=self.month - timedelta(days=1), description="Old", amount=Decimal("-999"), category=dining
        )
        # Another user's data must never leak in.
        other = get_user_model().objects.create_user("bob")
        Account.objects.create(owner=other, name="Bob's secret account", current_balance=1)

    def test_account_balance_lists_only_active_own_accounts(self):
        text = build_context(self.user, ACCOUNT_BALANCE)
        self.assertIn("- Checking (Checking): 2400.00 USD", text)
        self.assertNotIn("Old card", text)
        self.assertNotIn("Bob", text)

    def test_every_intent_gets_the_whole_history_not_just_this_month(self):
        for intent in (GENERAL, SPENDING_SUMMARY, TRANSACTION_SEARCH, ACCOUNT_BALANCE):
            with self.subTest(intent=intent):
                text = build_context(self.user, intent, question="anything")
                self.assertIn("Data on file: 5 transactions", text)
                self.assertIn(f"{self.month:%Y-%m} | 3,200.00 | 1,850.00 | 1,350.00 | 4", text)
                # Last month's spending is part of the history too.
                self.assertIn("| Old | -999.00 | Dining | Checking", text)
                self.assertIn("| Mystery charge | -10.00 | Uncategorized | Checking", text)

    def test_budget_status_flags_overspending(self):
        text = build_context(self.user, BUDGET_STATUS)
        self.assertIn("- Dining: budgeted 200.00, spent 340.00 (OVER BUDGET)", text)
        self.assertIn("- Rent: budgeted 1600.00, spent 1500.00\n", text + "\n")

    def test_question_filters_add_exact_totals(self):
        text = build_context(self.user, SPENDING_SUMMARY, question="how much did I spend on dining?")
        self.assertIn("Transactions matching the question (category Dining, money out only): 2 transaction(s), "
                      "total spent 1,339.00", text)

    def test_advice_combines_finances_and_market(self):
        text = build_context(self.user, FINANCIAL_ADVICE)
        self.assertIn("Account balances:", text)
        self.assertIn("Monthly cash flow:", text)
        self.assertIn("(OVER BUDGET)", text)
        self.assertIn("No market data", text)

    def test_market_data_only_for_market_and_advice(self):
        self.assertNotIn("Market data", build_context(self.user, SPENDING_SUMMARY))
        self.assertNotIn("No market data", build_context(self.user, GENERAL))

    def test_anonymous_users_get_no_personal_context(self):
        self.assertEqual(build_context(None, GENERAL), "")
        self.assertEqual(build_context(None, ACCOUNT_BALANCE), "")
        self.assertEqual(build_context(None, FINANCIAL_ADVICE), "")

    def test_empty_user_gets_explicit_no_data_messages(self):
        empty = get_user_model().objects.create_user("carol")
        text = build_context(empty, GENERAL)
        self.assertIn("The user has no accounts on file.", text)
        self.assertIn("not imported or entered any transactions", text)
        self.assertIn("no budgets set", text)


class MarketContextTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.aapl = Symbol.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            last_price=Decimal("329.40"),
            last_price_change_percent=Decimal("-2.6883"),
            last_quote_at=timezone.now(),
        )
        WatchlistItem.objects.create(owner=self.user, symbol=self.aapl)
        Account.objects.create(owner=self.user, name="Brokerage cash", current_balance=Decimal("800"))
        for n in range(4):
            NewsItem.objects.create(
                symbol=self.aapl,
                title=f"Long original title {n}",
                url=f"https://example.com/{n}",
                summary="" if n == 0 else f"Header {n}.",
                published_at=timezone.now() - timedelta(hours=n),
            )

    def test_watchlist_quotes_and_headlines(self):
        text = build_context(self.user, MARKET)
        self.assertIn("- AAPL (Apple Inc.): 329.40 USD, down 2.69% today", text)
        # Newest three only; an unsummarized item falls back to its title.
        self.assertIn("- Long original title 0", text)
        self.assertIn("- Header 1.", text)
        self.assertIn("- Header 2.", text)
        self.assertNotIn("Header 3.", text)
        # Market answers still see enough of the user's position to relate to it.
        self.assertIn("- Brokerage cash (Checking): 800.00 USD", text)
        self.assertIn("not imported or entered any transactions", text)

    def test_price_move_up_is_spelled_out(self):
        self.aapl.last_price_change_percent = Decimal("1.5")
        self.aapl.save()
        self.assertIn("up 1.50% today", build_context(self.user, MARKET))

    @mock.patch.object(context, "refresh_quote")
    def test_stale_quotes_are_refreshed_fresh_ones_are_not(self, refresh_quote):
        build_context(self.user, MARKET)
        refresh_quote.assert_not_called()
        Symbol.objects.filter(pk=self.aapl.pk).update(last_quote_at=timezone.now() - timedelta(hours=1))
        build_context(self.user, MARKET)
        refresh_quote.assert_called_once()

    @mock.patch.object(context.summarize_news_task, "apply_async")
    @mock.patch.object(context, "ingest_symbol", return_value={"quote": {}, "news_created": 2})
    @mock.patch.object(context, "get_or_create_symbol")
    def test_new_ticker_is_looked_up_and_ingested_for_signed_in_user(self, lookup, ingest_symbol, delay):
        nvda = Symbol.objects.create(ticker="NVDA", name="NVIDIA", last_quote_at=timezone.now())
        lookup.return_value = nvda
        text = build_context(self.user, MARKET, ["NVDA"])
        lookup.assert_called_once_with("NVDA")
        ingest_symbol.assert_called_once_with(nvda)
        delay.assert_called_once()
        self.assertIn("- NVDA (NVIDIA): price unavailable", text)
        self.assertIn("- AAPL", text)

    @mock.patch.object(context, "ingest_symbol")
    @mock.patch.object(context, "get_or_create_symbol")
    def test_anonymous_users_never_trigger_lookups(self, lookup, ingest_symbol):
        text = build_context(None, MARKET, ["AAPL", "ZZTOP"])
        lookup.assert_not_called()
        ingest_symbol.assert_not_called()
        self.assertIn("- AAPL (Apple Inc.)", text)
        self.assertNotIn("ZZTOP", text)
        self.assertNotIn("Account balances", text)


class GoalsContextTests(TestCase):
    def test_advice_includes_goals(self):
        from budget.models import Goal

        user = get_user_model().objects.create_user("alice")
        self.assertIn("no savings goals", build_context(user, FINANCIAL_ADVICE))
        Goal.objects.create(
            owner=user, name="Emergency fund", target_amount=Decimal("6000"), saved_amount=Decimal("1500"),
            target_date=date(2027, 6, 1),
        )
        self.assertIn(
            "- Emergency fund: saved 1500.00 of 6000.00 (remaining 4500.00, target date 2027-06-01)",
            build_context(user, FINANCIAL_ADVICE),
        )


class StockAnalysesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.symbols = [Symbol.objects.create(ticker=t, name=f"{t} Inc.") for t in ("AAPL", "MSFT", "NVDA", "AMZN")]
        for symbol in self.symbols:
            WatchlistItem.objects.create(owner=self.user, symbol=symbol)

    def analyses(self, user, intent, tickers=()):
        with mock.patch.object(context, "analyze_ticker", return_value={"stub": True}) as analyze, \
                mock.patch.object(context, "describe_analysis", return_value=["Return: up 1.0%."]), \
                mock.patch.object(context, "analysis_flags", return_value={"rsi": "neutral"}), \
                mock.patch.object(context, "get_or_create_symbol", side_effect=lambda t: Symbol.objects.get(ticker=t)):
            result = context.stock_analyses(user, intent, tickers)
        return result, analyze

    def test_named_tickers_are_analyzed(self):
        result, analyze = self.analyses(self.user, FINANCIAL_ADVICE, ["MSFT"])
        self.assertEqual(result, [{"ticker": "MSFT", "name": "MSFT Inc.", "facts": ["Return: up 1.0%."], "flags": {"rsi": "neutral"}}])
        analyze.assert_called_once_with("MSFT", fetch=True)

    def test_market_question_without_tickers_uses_the_start_of_the_watchlist(self):
        result, _ = self.analyses(self.user, MARKET)
        self.assertEqual(len(result), context.MAX_ANALYZED_SYMBOLS)

    def test_other_questions_get_no_analysis(self):
        self.assertEqual(self.analyses(self.user, SPENDING_SUMMARY)[0], [])

    def test_anonymous_users_only_get_cached_analyses(self):
        _, analyze = self.analyses(None, MARKET, ["AAPL"])
        analyze.assert_called_once_with("AAPL", fetch=False)

    def test_analysis_section_lands_in_the_context(self):
        text = build_context(self.user, MARKET, analyses=[{"ticker": "AAPL", "name": "Apple", "facts": ["Return: up 1.0%."]}])
        self.assertIn("Stock analysis (computed by the pandas and ta libraries", text)
        self.assertIn("AAPL (Apple):\n- Return: up 1.0%.", text)
