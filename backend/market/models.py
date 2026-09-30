from django.conf import settings
from django.db import models


class Symbol(models.Model):
    class AssetType(models.TextChoices):
        STOCK = "stock", "Stock"
        ETF = "etf", "ETF"
        CRYPTO = "crypto", "Crypto"
        INDEX = "index", "Index"

    ticker = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150, blank=True)
    asset_type = models.CharField(max_length=10, choices=AssetType.choices, default=AssetType.STOCK)
    currency = models.CharField(max_length=3, default="USD")
    last_price = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    last_price_change = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    last_price_change_percent = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    last_quote_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["ticker"]

    def __str__(self):
        return self.ticker


class NewsItem(models.Model):
    symbol = models.ForeignKey(Symbol, on_delete=models.CASCADE, related_name="news_items")
    title = models.CharField(max_length=500)
    url = models.URLField(max_length=500)
    source = models.CharField(max_length=150, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    summary = models.CharField(max_length=500, blank=True)
    # Times the model produced no usable headline; capped so one bad article
    # isn't retried forever (Ollama being unreachable doesn't count).
    summary_attempts = models.PositiveSmallIntegerField(default=0)
    fetched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-published_at", "-fetched_at"]
        unique_together = ["symbol", "url"]

    def __str__(self):
        return self.title


class WatchlistItem(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="watchlist_items")
    symbol = models.ForeignKey(Symbol, on_delete=models.CASCADE, related_name="watchlist_items")
    notes = models.CharField(max_length=255, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-added_at"]
        unique_together = ["owner", "symbol"]

    def __str__(self):
        return f"{self.owner} watching {self.symbol}"
