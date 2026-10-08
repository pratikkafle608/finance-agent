import math
from unittest import mock

import numpy as np
import pandas as pd
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from market.models import Symbol
from market.services import analysis
from market.services.analysis import compute_analysis, risk_metrics, signals


def series(values, start="2025-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def random_walk(days=500, seed=0, drift=0.0005, scale=0.01):
    returns = np.random.default_rng(seed).normal(drift, scale, days)
    return series(100 * np.cumprod(1 + returns))


class RiskMetricsTests(SimpleTestCase):
    def test_steady_growth_has_known_return_and_no_drawdown(self):
        # +0.1% every day for a full trading year.
        closes = series(100 * 1.001 ** np.arange(253))
        risk = risk_metrics(closes, closes, risk_free_rate=0.0)
        self.assertAlmostEqual(risk["total_return"], 1.001**252 - 1, places=4)
        self.assertAlmostEqual(risk["annualized_return"], risk["total_return"], places=4)
        self.assertAlmostEqual(risk["volatility"], 0.0, places=6)
        self.assertEqual(risk["max_drawdown"], 0.0)
        self.assertIsNone(risk["sharpe"])  # zero volatility: undefined, not infinite

    def test_drawdown_is_measured_from_the_peak_before_the_trough(self):
        closes = series([100, 120, 90, 110, 130, 117] * 10)
        risk = risk_metrics(closes, closes, risk_free_rate=0.0)
        self.assertAlmostEqual(risk["max_drawdown"], 90 / 130 - 1, places=4)
        self.assertLess(risk["max_drawdown_peak"], risk["max_drawdown_trough"])

    def test_beta_is_twice_the_market_for_a_doubled_mover(self):
        market = random_walk()
        stock = series(100 * np.cumprod(1 + 2 * market.pct_change().fillna(0).to_numpy()))
        risk = risk_metrics(stock, market, risk_free_rate=0.0)
        self.assertAlmostEqual(risk["beta"], 2.0, places=2)
        self.assertAlmostEqual(risk["correlation"], 1.0, places=2)

    def test_beta_needs_overlapping_days(self):
        stock = random_walk()
        market = series(stock.to_numpy(), start="1990-01-01")  # no shared dates
        self.assertIsNone(risk_metrics(stock, market, risk_free_rate=0.0)["beta"])

    def test_only_the_last_trading_year_counts(self):
        closes = series([50.0] * 300 + [100.0] * 253)
        self.assertEqual(risk_metrics(closes, closes, 0.0)["total_return"], 0.0)


class SignalsTests(SimpleTestCase):
    def latest(self, **overrides):
        values = {"close": 100.0, "sma50": 95.0, "sma200": 90.0, "rsi": 50.0, "macd_hist": 0.5,
                  "bb_upper": 105.0, "bb_lower": 95.0}
        return {**values, **overrides}

    def tones(self, **overrides):
        return {s["name"]: s["tone"] for s in signals(self.latest(**overrides))}

    def test_uptrend_reads_good(self):
        tones = self.tones()
        self.assertEqual(tones["Long-term trend"], "good")
        self.assertEqual(tones["50 vs 200-day"], "good")
        self.assertEqual(tones["Momentum (RSI)"], "neutral")
        self.assertEqual(tones["Volatility bands"], "neutral")

    def test_extremes_are_warnings(self):
        self.assertEqual(self.tones(rsi=75)["Momentum (RSI)"], "warn")
        self.assertEqual(self.tones(rsi=25)["Momentum (RSI)"], "warn")
        self.assertEqual(self.tones(close=110)["Volatility bands"], "warn")

    def test_missing_indicators_are_skipped(self):
        names = [s["name"] for s in signals(self.latest(sma200=None))]
        self.assertNotIn("Long-term trend", names)
        self.assertNotIn("50 vs 200-day", names)


class ComputeAnalysisTests(SimpleTestCase):
    def test_too_little_history_returns_none(self):
        closes = random_walk(days=10)
        self.assertIsNone(compute_analysis(closes, closes, 0.0))

    def test_result_is_json_safe_and_charts_a_year(self):
        closes = random_walk(days=500)
        result = compute_analysis(closes, random_walk(days=500, seed=1), 0.04)
        self.assertEqual(len(result["series"]), analysis.TRADING_DAYS)
        for value in [*result["indicators"].values(), *result["risk"].values()]:
            if isinstance(value, float):
                self.assertFalse(math.isnan(value) or math.isinf(value))
        self.assertTrue(0 <= result["indicators"]["rsi"] <= 100)

    def test_short_history_leaves_long_averages_empty(self):
        result = compute_analysis(random_walk(days=60), random_walk(days=60, seed=1), 0.0)
        self.assertIsNone(result["indicators"]["sma200"])
        self.assertIsNone(result["series"][0]["sma50"])


class AnalysisApiTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.symbol = Symbol.objects.create(ticker="AAPL")
        self.client.force_authenticate(get_user_model().objects.create_user("alice"))

    def fetch(self, ticker, period="2y"):
        return pd.Series(dtype=float) if ticker == "^IRX" else random_walk(seed=len(ticker))

    def test_analysis_endpoint_is_cached(self):
        with mock.patch.object(analysis, "fetch_daily_closes", side_effect=self.fetch) as fetch:
            first = self.client.get(f"/api/market/symbols/{self.symbol.id}/analysis/")
            second = self.client.get(f"/api/market/symbols/{self.symbol.id}/analysis/")
        self.assertEqual(first.status_code, 200)
        body = first.json()
        self.assertEqual(body["ticker"], "AAPL")
        self.assertEqual(body["benchmark"], "SPY")
        self.assertEqual(body["risk"]["risk_free_rate"], 0.0)
        self.assertEqual(second.json(), body)
        self.assertEqual(fetch.call_count, 3)  # stock, benchmark, T-bill - once

    def test_no_history_is_503(self):
        with mock.patch.object(analysis, "fetch_daily_closes", return_value=pd.Series(dtype=float)):
            response = self.client.get(f"/api/market/symbols/{self.symbol.id}/analysis/")
        self.assertEqual(response.status_code, 503)

    def test_requires_authentication(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f"/api/market/symbols/{self.symbol.id}/analysis/").status_code, 403)
