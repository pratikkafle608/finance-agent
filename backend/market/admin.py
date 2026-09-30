from django.contrib import admin

from .models import NewsItem, Symbol, WatchlistItem


@admin.register(Symbol)
class SymbolAdmin(admin.ModelAdmin):
    list_display = ["ticker", "name", "asset_type", "currency", "last_price", "last_quote_at"]
    search_fields = ["ticker", "name"]


@admin.register(WatchlistItem)
class WatchlistItemAdmin(admin.ModelAdmin):
    list_display = ["owner", "symbol", "added_at"]


@admin.register(NewsItem)
class NewsItemAdmin(admin.ModelAdmin):
    list_display = ["title", "symbol", "source", "published_at"]
    list_filter = ["source"]
    search_fields = ["title", "summary"]
