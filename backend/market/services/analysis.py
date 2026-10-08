"""Risk/return and technical-indicator analysis of a ticker's daily closes.

Prices come from yfinance; returns, volatility and drawdown are plain pandas,
the indicators (moving averages, RSI, MACD, Bollinger Bands) come from `ta`.
"""

import logging
import math

import pandas as pd
from django.core.cache import cache
from ta.momentum import RSIIndicator
from ta.trend import MACD, SMAIndicator
from ta.volatility import BollingerBands

from .market_data import fetch_daily_closes

logger = logging.getLogger(__name__)

TRADING_DAYS = 252
MIN_DAYS = 30  # fewer closes than this and the numbers mean nothing
BENCHMARK = "SPY"
# 13-week US Treasury bill yield, quoted in percent: the usual risk-free rate for Sharpe.
RISK_FREE_TICKER = "^IRX"
CACHE_SECONDS = 15 * 60

RSI_OVERBOUGHT = 70
RSI_OVERSOLD = 30


def _num(value, digits: int = 4) -> float | None:
    """JSON-safe float: NaN/inf (an indicator without enough history) -> None."""
    if value is None:
        return None
    value = float(value)
    return None if math.isnan(value) or math.isinf(value) else round(value, digits)


def risk_metrics(closes: pd.Series, benchmark: pd.Series, risk_free_rate: float) -> dict:
    """Return, volatility, drawdown, Sharpe and beta over the last trading
    year (or all of `closes` if shorter). Rates are fractions: 0.12 = 12%."""
    window = closes.iloc[-(TRADING_DAYS + 1) :]
    returns = window.pct_change().dropna()
    years = len(returns) / TRADING_DAYS

    total_return = window.iloc[-1] / window.iloc[0] - 1
    annualized_return = (1 + total_return) ** (1 / years) - 1
    volatility = returns.std() * math.sqrt(TRADING_DAYS)
    # A flat or perfectly steady price leaves only rounding noise in the volatility.
    sharpe = (annualized_return - risk_free_rate) / volatility if volatility > 1e-9 else None

    drawdowns = window / window.cummax() - 1
    trough = drawdowns.idxmin()
    peak = window.loc[:trough].idxmax()

    beta = correlation = None
    paired = pd.concat([returns, benchmark.pct_change()], axis=1, join="inner").dropna()
    if len(paired) >= MIN_DAYS:
        stock, market = paired.iloc[:, 0], paired.iloc[:, 1]
        if market.var() > 0:
            beta = stock.cov(market) / market.var()
            correlation = stock.corr(market)

    return {
        "start": window.index[0].date().isoformat(),
        "end": window.index[-1].date().isoformat(),
        "total_return": _num(total_return),
        "annualized_return": _num(annualized_return),
        "volatility": _num(volatility),
        "max_drawdown": _num(drawdowns.min()),
        "max_drawdown_peak": peak.date().isoformat(),
        "max_drawdown_trough": trough.date().isoformat(),
        "sharpe": _num(sharpe, 2),
        "beta": _num(beta, 2),
        "correlation": _num(correlation, 2),
        "risk_free_rate": _num(risk_free_rate),
    }


def indicator_frame(closes: pd.Series) -> pd.DataFrame:
    macd = MACD(closes)
    bands = BollingerBands(closes, window=20, window_dev=2)
    return pd.DataFrame(
        {
            "close": closes,
            "sma50": SMAIndicator(closes, window=50).sma_indicator(),
            "sma200": SMAIndicator(closes, window=200).sma_indicator(),
            "rsi": RSIIndicator(closes, window=14).rsi(),
            "macd": macd.macd(),
            "macd_signal": macd.macd_signal(),
            "macd_hist": macd.macd_diff(),
            "bb_upper": bands.bollinger_hband(),
            "bb_middle": bands.bollinger_mavg(),
            "bb_lower": bands.bollinger_lband(),
        }
    )


def signals(latest: dict) -> list[dict]:
    """Plain-language readings of the latest indicator values. tone is
    good / bad / warn / neutral; these describe the chart, they don't predict it."""
    out = []
    close, sma50, sma200 = latest["close"], latest["sma50"], latest["sma200"]
    if sma200 is not None:
        above = close >= sma200
        out.append(
            {
                "name": "Long-term trend",
                "reading": f"Price is {'above' if above else 'below'} its 200-day average",
                "tone": "good" if above else "bad",
            }
        )
    if sma50 is not None and sma200 is not None:
        golden = sma50 >= sma200
        out.append(
            {
                "name": "50 vs 200-day",
                "reading": "50-day average above the 200-day (golden cross)"
                if golden
                else "50-day average below the 200-day (death cross)",
                "tone": "good" if golden else "bad",
            }
        )
    if latest["rsi"] is not None:
        rsi = latest["rsi"]
        if rsi >= RSI_OVERBOUGHT:
            reading, tone = f"RSI {rsi:.0f}: overbought, has risen fast", "warn"
        elif rsi <= RSI_OVERSOLD:
            reading, tone = f"RSI {rsi:.0f}: oversold, has fallen fast", "warn"
        else:
            reading, tone = f"RSI {rsi:.0f}: neutral", "neutral"
        out.append({"name": "Momentum (RSI)", "reading": reading, "tone": tone})
    if latest["macd_hist"] is not None:
        rising = latest["macd_hist"] >= 0
        out.append(
            {
                "name": "MACD",
                "reading": "MACD above its signal line (momentum building)"
                if rising
                else "MACD below its signal line (momentum fading)",
                "tone": "good" if rising else "bad",
            }
        )
    if latest["bb_upper"] is not None and latest["bb_lower"] is not None:
        if close > latest["bb_upper"]:
            reading, tone = "Above the upper Bollinger Band: stretched high", "warn"
        elif close < latest["bb_lower"]:
            reading, tone = "Below the lower Bollinger Band: stretched low", "warn"
        else:
            reading, tone = "Inside its Bollinger Bands: normal range", "neutral"
        out.append({"name": "Volatility bands", "reading": reading, "tone": tone})
    return out


def compute_analysis(closes: pd.Series, benchmark: pd.Series, risk_free_rate: float) -> dict | None:
    """Everything the analysis endpoint returns, from daily closes. None if
    there's too little history."""
    closes = closes.dropna()
    if len(closes) < MIN_DAYS:
        return None
    frame = indicator_frame(closes)
    latest = {column: _num(value) for column, value in frame.iloc[-1].items()}
    chart = frame.iloc[-TRADING_DAYS:][["close", "sma50", "sma200", "bb_upper", "bb_lower"]]
    return {
        "as_of": closes.index[-1].date().isoformat(),
        "benchmark": BENCHMARK,
        "risk": risk_metrics(closes, benchmark, risk_free_rate),
        "indicators": latest,
        "signals": signals(latest),
        "series": [
            {"t": day.date().isoformat(), **{column: _num(value) for column, value in row.items()}}
            for day, row in chart.iterrows()
        ],
    }


def risk_free_rate() -> float:
    """Latest 13-week T-bill yield as a fraction; 0 if Yahoo has none."""
    closes = fetch_daily_closes(RISK_FREE_TICKER, period="5d")
    return float(closes.iloc[-1]) / 100 if len(closes) else 0.0


def analyze_ticker(ticker: str) -> dict | None:
    """Cached for a while: three Yahoo downloads per call, and daily data
    doesn't change minute to minute."""
    key = f"market:analysis:{ticker.upper()}"
    if (cached := cache.get(key)) is not None:
        return cached
    closes = fetch_daily_closes(ticker)
    benchmark = closes if ticker.upper() == BENCHMARK else fetch_daily_closes(BENCHMARK)
    result = compute_analysis(closes, benchmark, risk_free_rate())
    if result is not None:
        result["ticker"] = ticker.upper()
        cache.set(key, result, CACHE_SECONDS)
    return result
