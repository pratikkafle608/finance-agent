import html
import logging
import re
from datetime import datetime, timezone

import httpx
import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)


def _get_any(mapping, *keys):
    for key in keys:
        value = mapping.get(key)
        if value is not None:
            return value
    return None


def fetch_quote(ticker: str) -> dict:
    """Latest price snapshot for a ticker via yfinance's fast_info."""
    info = dict(yf.Ticker(ticker).fast_info)
    price = _get_any(info, "lastPrice", "last_price")
    previous_close = _get_any(info, "previousClose", "previous_close")

    change = None
    change_percent = None
    if price is not None and previous_close:
        change = price - previous_close
        change_percent = (change / previous_close) * 100

    return {
        "price": price,
        "previous_close": previous_close,
        "change": change,
        "change_percent": change_percent,
        "currency": _get_any(info, "currency"),
    }


# range -> (yfinance period, bar interval)
HISTORY_RANGES = {
    "5d": ("5d", "30m"),
    "1mo": ("1mo", "1d"),
    "6mo": ("6mo", "1d"),
    "1y": ("1y", "1wk"),
}


def fetch_history(ticker: str, range_key: str = "1mo") -> list[dict]:
    """Closing prices for a chart, oldest first: [{"t": iso, "close": float}].
    Returns [] if Yahoo fails.
    """
    period, interval = HISTORY_RANGES[range_key]
    try:
        frame = yf.Ticker(ticker).history(period=period, interval=interval)
    except Exception:
        logger.warning("yfinance history fetch failed for %s", ticker, exc_info=True)
        return []
    if frame is None or frame.empty or "Close" not in frame:
        return []
    return [
        {"t": timestamp.isoformat(), "close": round(float(close), 4)}
        for timestamp, close in frame["Close"].dropna().items()
    ]


def fetch_daily_closes(ticker: str, period: str = "2y"):
    """Daily closing prices as a pandas Series indexed by date, oldest
    first. Empty if Yahoo fails."""
    try:
        frame = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=True)
    except Exception:
        logger.warning("yfinance daily history fetch failed for %s", ticker, exc_info=True)
        return pd.Series(dtype=float)
    if frame is None or frame.empty or "Close" not in frame:
        return pd.Series(dtype=float)
    closes = frame["Close"].dropna().astype(float)
    # Exchange-local timestamps -> plain dates, so different tickers line up by day.
    closes.index = pd.DatetimeIndex(closes.index).tz_localize(None).normalize()
    return closes


def fetch_profile(ticker: str) -> dict | None:
    """Display name and asset type for a ticker, or None if Yahoo doesn't
    recognise it (used to validate tickers before creating a Symbol).
    """
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        logger.warning("yfinance profile fetch failed for %s", ticker, exc_info=True)
        return None
    if not info.get("quoteType") or info.get("quoteType") == "NONE":
        return None
    return {
        "name": info.get("longName") or info.get("shortName") or "",
        "quote_type": info.get("quoteType"),
        "currency": info.get("currency") or "USD",
    }


def fetch_news(ticker: str, limit: int = 5) -> list[dict]:
    """Recent news for a ticker. Yahoo's news endpoints are undocumented and
    frequently rate-limit or 500 regardless of query correctness: the
    ticker stream (Ticker.get_news) is tried first, then the search
    endpoint, and any failure degrades to an empty list instead of raising.
    """
    try:
        raw_items = yf.Ticker(ticker).get_news(count=limit) or []
    except Exception:
        logger.warning("yfinance ticker news fetch failed for %s", ticker, exc_info=True)
        raw_items = []
    if raw_items:
        return raw_items[:limit]

    try:
        search_items = yf.Search(ticker, news_count=limit * 2, max_results=1).news or []
    except Exception:
        logger.warning("yfinance search news fetch failed for %s", ticker, exc_info=True)
        return []
    # Search matches free text, so keep only stories Yahoo tags with this ticker.
    related = [item for item in search_items if ticker.upper() in (item.get("relatedTickers") or [])]
    return (related or search_items)[:limit]


_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
    ),
}
_BOILERPLATE = re.compile(
    r"not a broker-dealer|pays us for|sign up|subscribe|newsletter|all rights reserved|cookie",
    re.IGNORECASE,
)


def fetch_article_text(url: str, max_chars: int = 2500) -> str:
    """Best-effort plain text of a news article's body paragraphs, trimmed to
    max_chars so it fits the small model's context. Returns "" on failure.
    """
    try:
        response = httpx.get(url, headers=_BROWSER_HEADERS, follow_redirects=True, timeout=15.0)
        response.raise_for_status()
    except httpx.HTTPError:
        logger.warning("article fetch failed for %s", url, exc_info=True)
        return ""

    page = re.sub(r"<(script|style)\b.*?</\1>", "", response.text, flags=re.S | re.I)
    paragraphs = []
    for raw in re.findall(r"<p(?:\s[^>]*)?>(.*?)</p>", page, flags=re.S):
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw))).strip()
        if len(text) > 80 and not _BOILERPLATE.search(text):
            paragraphs.append(text)

    return " ".join(paragraphs)[:max_chars]


def normalize_news_item(raw_item: dict) -> dict | None:
    """Adapts Yahoo's ncp `tickerStream` article shape (article['content'][...])
    to a flat dict, with light fallbacks for older flat news payloads.
    """
    content = raw_item.get("content") or raw_item
    title = content.get("title")
    if not title:
        return None

    url = (
        (content.get("canonicalUrl") or {}).get("url")
        or (content.get("clickThroughUrl") or {}).get("url")
        or raw_item.get("link")
    )
    if not url:
        return None

    # Search results carry only a title; ingest fetches the article body
    # when this comes back empty.
    body = content.get("summary") or content.get("description") or ""
    source = (content.get("provider") or {}).get("displayName") or raw_item.get("publisher") or ""

    published_at = None
    pub_date = content.get("pubDate") or content.get("displayTime")
    if pub_date:
        try:
            published_at = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
        except ValueError:
            published_at = None
    elif raw_item.get("providerPublishTime"):
        published_at = datetime.fromtimestamp(raw_item["providerPublishTime"], tz=timezone.utc)

    return {
        "title": title,
        "body": body,
        "url": url,
        "source": source,
        "published_at": published_at,
    }
