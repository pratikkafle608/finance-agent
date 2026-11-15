from django.test import SimpleTestCase

from assistant.intent import (
    ACCOUNT_BALANCE,
    BUDGET_STATUS,
    FINANCIAL_ADVICE,
    GENERAL,
    MARKET,
    MAX_TICKERS,
    SEC_FILINGS,
    SPENDING_SUMMARY,
    TRANSACTION_SEARCH,
    classify_intent,
    extract_tickers,
)


class ClassifyIntentTests(SimpleTestCase):
    def assertIntent(self, message, expected, tickers=()):
        self.assertEqual(classify_intent(message, tickers), expected, message)

    def test_sec_filings(self):
        for message in [
            "What did Icahn file this week?",
            "any new Form 4 from Ackman?",
            "Show me the latest 13D/A filings",
            "Is there insider selling at $NVDA?",
            "what did the billionaires I track buy",
            "Should I buy what Icahn bought in his latest schedule 13D?",
        ]:
            self.assertIntent(message, SEC_FILINGS)

    def test_tax_filing_and_disputes_are_not_sec_filings(self):
        self.assertIntent("when is my tax filing due", GENERAL)
        self.assertIntent("I filed a dispute on a charge", TRANSACTION_SEARCH)

    def test_financial_advice(self):
        for message in [
            "Should I invest $1000 in AAPL?",
            "Can I afford a new car?",
            "how much should I have in savings?",
            "tips to save more",
            "Is my portfolio too risky?",
            "When can I retire?",
            "How do I pay off my debt faster?",
            "Am I on track for my goals?",
        ]:
            self.assertIntent(message, FINANCIAL_ADVICE)

    def test_market(self):
        for message in ["How are the markets today?", "any news on tech stocks", "show my watchlist", "is crypto up"]:
            self.assertIntent(message, MARKET)

    def test_budget_status(self):
        self.assertIntent("Am I over budget this month?", BUDGET_STATUS)

    def test_account_balance(self):
        self.assertIntent("what's my savings balance", ACCOUNT_BALANCE)
        self.assertIntent("how much money do I have left", ACCOUNT_BALANCE)

    def test_spending_summary(self):
        self.assertIntent("How much did I spend on food?", SPENDING_SUMMARY)

    def test_transaction_search(self):
        self.assertIntent("show my recent transactions", TRANSACTION_SEARCH)

    def test_general(self):
        self.assertIntent("what is inflation", GENERAL)

    def test_ticker_without_keyword_is_market(self):
        self.assertIntent("How is NVDA doing?", MARKET, tickers=["NVDA"])

    def test_advice_wins_over_market(self):
        self.assertIntent("Should I buy more NVDA stock?", FINANCIAL_ADVICE, tickers=["NVDA"])


class ExtractTickersTests(SimpleTestCase):
    def test_cashtags_always_count_and_are_uppercased(self):
        self.assertEqual(extract_tickers("thoughts on $aapl and $BRK-B?"), ["AAPL", "BRK-B"])

    def test_dollar_amounts_are_not_tickers(self):
        self.assertEqual(extract_tickers("Should I invest $1000 or $1,500?"), [])

    def test_bare_words_need_to_be_known(self):
        message = "Should I buy NVDA or IBM in my IRA?"
        self.assertEqual(extract_tickers(message, frozenset({"NVDA"})), ["NVDA"])

    def test_deduplicates_preserving_order(self):
        self.assertEqual(extract_tickers("$MSFT vs AAPL vs $msft", frozenset({"AAPL"})), ["MSFT", "AAPL"])

    def test_caps_ticker_count(self):
        message = " ".join(f"$T{i}" for i in range(MAX_TICKERS + 3))
        self.assertEqual(len(extract_tickers(message)), MAX_TICKERS)
