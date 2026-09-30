from rest_framework import serializers

from .models import NewsItem, Symbol, WatchlistItem
from .services.ingest import get_or_create_symbol


class SymbolSerializer(serializers.ModelSerializer):
    class Meta:
        model = Symbol
        fields = [
            "id",
            "ticker",
            "name",
            "asset_type",
            "currency",
            "last_price",
            "last_price_change",
            "last_price_change_percent",
            "last_quote_at",
        ]
        read_only_fields = [
            "id",
            "last_price",
            "last_price_change",
            "last_price_change_percent",
            "last_quote_at",
        ]


class NewsItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = NewsItem
        fields = ["id", "title", "url", "source", "published_at", "summary", "fetched_at"]
        read_only_fields = fields


class WatchlistItemSerializer(serializers.ModelSerializer):
    symbol = SymbolSerializer(read_only=True)
    symbol_id = serializers.PrimaryKeyRelatedField(
        queryset=Symbol.objects.all(), source="symbol", write_only=True, required=False
    )
    ticker = serializers.CharField(write_only=True, required=False, max_length=20)

    class Meta:
        model = WatchlistItem
        fields = ["id", "symbol", "symbol_id", "ticker", "notes", "added_at"]
        read_only_fields = ["id", "added_at"]

    def validate(self, attrs):
        ticker = attrs.pop("ticker", None)
        if ticker and "symbol" not in attrs:
            symbol = get_or_create_symbol(ticker)
            if symbol is None:
                raise serializers.ValidationError({"ticker": f"Unknown ticker '{ticker.upper()}'."})
            attrs["symbol"] = symbol
        if "symbol" not in attrs and self.instance is None:
            raise serializers.ValidationError("Provide either 'ticker' or 'symbol_id'.")

        symbol = attrs.get("symbol")
        user = self.context["request"].user
        duplicate = WatchlistItem.objects.filter(owner=user, symbol=symbol)
        if self.instance is not None:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if symbol is not None and duplicate.exists():
            raise serializers.ValidationError(f"{symbol.ticker} is already on your watchlist.")
        return attrs
