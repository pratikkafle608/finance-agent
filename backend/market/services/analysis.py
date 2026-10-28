"""Risk/return and technical-indicator analysis of a ticker's daily closes.

Prices come from yfinance; returns, volatility and drawdown are plain pandas,
the indicators (moving averages, RSI, MACD, Bollinger Bands) come from `ta`.
"""

import logging
import math
from datetime import date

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

    # The market over the same dates, so "volatile" and "did well" have a yardstick.
    benchmark_return = benchmark_volatility = None
    market_window = benchmark.loc[window.index[0] : window.index[-1]].dropna()
    if len(market_window) >= MIN_DAYS:
        benchmark_return = market_window.iloc[-1] / market_window.iloc[0] - 1
        benchmark_volatility = market_window.pct_change().std() * math.sqrt(TRADING_DAYS)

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
        "benchmark_return": _num(benchmark_return),
        "benchmark_volatility": _num(benchmark_volatility),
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


def _closes(ticker: str, period: str = "2y") -> pd.Series:
    """Daily closes, cached: the benchmark and T-bill series are shared by
    every ticker analyzed."""
    key = f"market:closes:{ticker.upper()}:{period}"
    if (cached := cache.get(key)) is not None:
        return cached
    closes = fetch_daily_closes(ticker, period=period)
    if len(closes):
        cache.set(key, closes, CACHE_SECONDS)
    return closes


def risk_free_rate() -> float:
    """Latest 13-week T-bill yield as a fraction; 0 if Yahoo has none."""
    closes = _closes(RISK_FREE_TICKER, period="5d")
    return float(closes.iloc[-1]) / 100 if len(closes) else 0.0


def analyze_ticker(ticker: str, fetch: bool = True) -> dict | None:
    """Cached for a while: daily data doesn't change minute to minute. With
    fetch=False only an already-cached result is returned (no Yahoo calls)."""
    key = f"market:analysis:{ticker.upper()}"
    if (cached := cache.get(key)) is not None or not fetch:
        return cached
    closes = _closes(ticker)
    result = compute_analysis(closes, _closes(BENCHMARK), risk_free_rate())
    if result is not None:
        result["ticker"] = ticker.upper()
        cache.set(key, result, CACHE_SECONDS)
    return result


def _pct(fraction: float) -> str:
    return f"{abs(fraction) * 100:.1f}%"


def _move(fraction: float) -> str:
    # Spelled out: the small model tends to drop a leading minus sign.
    return f"{'up' if fraction >= 0 else 'down'} {_pct(fraction)}"


def _day(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day:%b} {day.day}, {day.year}"


def describe_analysis(result: dict, currency: str = "USD") -> list[str]:
    """The analysis as short, exact sentences: what the assistant model is
    asked to paraphrase, and the wording used when it can't be trusted to.
    Every interpretation is decided here, not left to the model."""
    risk, ind, bench = result["risk"], result["indicators"], result["benchmark"]
    lines = [
        f"Last close: {ind['close']:.2f} {currency} on {_day(result['as_of'])}.",
        f"Return over the past year ({_day(risk['start'])} to {_day(risk['end'])}): {_move(risk['total_return'])}.",
    ]
    if risk["benchmark_return"] is not None:
        lines.append(f"The S&P 500 ({bench}) over the same dates: {_move(risk['benchmark_return'])}.")
    swing = f"Volatility over the past year: {_pct(risk['volatility'])} annualized (how much the price swings)"
    if risk["benchmark_volatility"] is not None:
        more = risk["volatility"] > risk["benchmark_volatility"]
        swing += (
            f"; it is {'more' if more else 'less'} volatile than the S&P 500, "
            f"whose volatility was {_pct(risk['benchmark_volatility'])}"
        )
    lines.append(swing + ".")
    lines.append(
        f"Worst drop: down {_pct(risk['max_drawdown'])} from its peak on {_day(risk['max_drawdown_peak'])} "
        f"to its low on {_day(risk['max_drawdown_trough'])}."
    )
    if risk["sharpe"] is not None:
        sharpe = risk["sharpe"]
        verdict = "strong" if sharpe >= 1 else "positive but modest" if sharpe > 0 else "negative (it did worse than cash)"
        lines.append(
            f"Sharpe ratio: {sharpe:.2f}, {verdict} return for the risk taken, "
            f"measured against the {_pct(risk['risk_free_rate'])} Treasury bill rate."
        )
    if risk["beta"] is not None:
        beta = risk["beta"]
        # Beta is easily misread as overall riskiness; volatility above says that.
        lines.append(
            f"Beta vs the S&P 500: {beta:.2f}, meaning that when the market moved, this stock "
            f"on average moved {beta:.2f} times as much in the same direction "
            "(beta measures how closely it follows the market, not its overall risk)."
        )
    averages = [
        f"{'above' if ind['close'] >= ind[key] else 'below'} its {label} average of {ind[key]:.2f}"
        for key, label in (("sma50", "50-day"), ("sma200", "200-day"))
        if ind[key] is not None
    ]
    if averages:
        lines.append(f"Price is {' and '.join(averages)}.")
    lines += [f"{s['name']}: {s['reading']}." for s in result["signals"] if s["name"] != "Long-term trend"]
    return lines


def analysis_flags(result: dict) -> dict:
    """The qualitative verdicts behind describe_analysis, for checking that a
    reworded answer doesn't contradict them. None where there's no verdict."""
    risk, ind = result["risk"], result["indicators"]
    more_volatile = None
    if risk["benchmark_volatility"] is not None:
        more_volatile = risk["volatility"] > risk["benchmark_volatility"]
    trend = None
    if ind["sma50"] is not None and ind["sma200"] is not None:
        above = [ind["close"] >= ind["sma50"], ind["close"] >= ind["sma200"], ind["sma50"] >= ind["sma200"]]
        trend = "up" if all(above) else "down" if not any(above) else "mixed"
    rsi = None
    if ind["rsi"] is not None:
        rsi = "overbought" if ind["rsi"] >= RSI_OVERBOUGHT else "oversold" if ind["rsi"] <= RSI_OVERSOLD else "neutral"
    macd = None if ind["macd_hist"] is None else "up" if ind["macd_hist"] >= 0 else "down"
    cross = None
    if ind["sma50"] is not None and ind["sma200"] is not None:
        cross = "golden" if ind["sma50"] >= ind["sma200"] else "death"
    beta = None
    if risk["beta"] is not None:
        beta = "high" if risk["beta"] > 1.05 else "low" if risk["beta"] < 0.95 else "market"
    return {"more_volatile": more_volatile, "trend": trend, "cross": cross, "rsi": rsi, "macd": macd, "beta": beta}
