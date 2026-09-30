from datetime import datetime, timezone

from ..models import NewsItem, Symbol
from .market_data import fetch_article_text, fetch_news, fetch_profile, fetch_quote, normalize_news_item
from .summarize import summarize_news

_ASSET_TYPES = {
    "EQUITY": Symbol.AssetType.STOCK,
    "ETF": Symbol.AssetType.ETF,
    "MUTUALFUND": Symbol.AssetType.ETF,
    "CRYPTOCURRENCY": Symbol.AssetType.CRYPTO,
    "INDEX": Symbol.AssetType.INDEX,
}


def get_or_create_symbol(ticker: str) -> Symbol | None:
    """Returns the Symbol for a ticker, creating it from Yahoo's profile the
    first time. Returns None when Yahoo doesn't recognise the ticker.
    """
    ticker = ticker.strip().upper()
    symbol = Symbol.objects.filter(ticker=ticker).first()
    if symbol:
        return symbol

    profile = fetch_profile(ticker)
    if profile is None:
        return None
    return Symbol.objects.create(
        ticker=ticker,
        name=profile["name"][:150],
        asset_type=_ASSET_TYPES.get(profile["quote_type"], Symbol.AssetType.STOCK),
        currency=profile["currency"][:3],
    )


def refresh_quote(symbol: Symbol) -> dict:
    quote = fetch_quote(symbol.ticker)
    if quote.get("price") is not None:
        symbol.last_price = round(quote["price"], 4)
        symbol.last_price_change = round(quote["change"], 4) if quote["change"] is not None else None
        symbol.last_price_change_percent = (
            round(quote["change_percent"], 4) if quote["change_percent"] is not None else None
        )
        symbol.last_quote_at = datetime.now(timezone.utc)
        symbol.save(
            update_fields=["last_price", "last_price_change", "last_price_change_percent", "last_quote_at"]
        )
    return quote


def ingest_symbol(symbol: Symbol, news_limit: int = 5) -> dict:
    """Refreshes a Symbol's price snapshot and stores any new headlines.
    New items are saved with an empty summary; summarize_pending_news()
    fills those in separately because each summary is a slow LLM call.
    """
    quote = refresh_quote(symbol)

    news_created = 0
    for raw_item in fetch_news(symbol.ticker, limit=news_limit):
        parsed = normalize_news_item(raw_item)
        if parsed is None:
            continue
        _, created = NewsItem.objects.get_or_create(
            symbol=symbol,
            url=parsed["url"][:500],
            defaults={
                "title": parsed["title"][:500],
                "source": parsed["source"][:150],
                "published_at": parsed["published_at"],
            },
        )
        news_created += int(created)

    return {"quote": quote, "news_created": news_created}


def summarize_news_item(item: NewsItem) -> bool:
    """Condenses one stored article into a one-sentence headline. Returns
    False (leaving the item pending for a later retry) if the model failed.
    """
    body = fetch_article_text(item.url)
    headline = summarize_news(item.title, body)
    if not headline:
        return False
    item.summary = headline[:500]
    item.save(update_fields=["summary"])
    return True


def summarize_pending_news(limit: int = 10) -> int:
    """Summarizes the newest not-yet-summarized items, at most `limit` per call."""
    pending = NewsItem.objects.filter(summary="").order_by("-published_at", "-fetched_at")[:limit]
    return sum(summarize_news_item(item) for item in pending)
