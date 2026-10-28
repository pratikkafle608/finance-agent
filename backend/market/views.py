from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Symbol, WatchlistItem
from .serializers import NewsItemSerializer, SymbolSerializer, WatchlistItemSerializer
from .services.analysis import analyze_ticker
from .services.ingest import ingest_symbol
from .services.market_data import HISTORY_RANGES, fetch_history
from .tasks import enqueue, refresh_symbol, summarize_news_task


class SymbolViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Symbol.objects.all()
    serializer_class = SymbolSerializer
    permission_classes = [permissions.IsAuthenticated]

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        symbol = self.get_object()
        result = ingest_symbol(symbol)
        if result["news_created"]:
            enqueue(summarize_news_task)
        return Response(
            {
                "symbol": SymbolSerializer(symbol).data,
                "quote": result["quote"],
                "news_created": result["news_created"],
            }
        )

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        range_key = request.query_params.get("range", "1mo")
        if range_key not in HISTORY_RANGES:
            return Response(
                {"error": f"range must be one of: {', '.join(HISTORY_RANGES)}"}, status=status.HTTP_400_BAD_REQUEST
            )
        symbol = self.get_object()
        return Response({"ticker": symbol.ticker, "range": range_key, "points": fetch_history(symbol.ticker, range_key)})

    @action(detail=True, methods=["get"])
    def analysis(self, request, pk=None):
        symbol = self.get_object()
        result = analyze_ticker(symbol.ticker)
        if result is None:
            return Response(
                {"error": "Not enough price history to analyze right now."}, status=status.HTTP_503_SERVICE_UNAVAILABLE
            )
        return Response(result)

    @action(detail=True, methods=["get"])
    def news(self, request, pk=None):
        symbol = self.get_object()
        items = symbol.news_items.all()[:20]
        return Response(NewsItemSerializer(items, many=True).data)


class WatchlistItemViewSet(viewsets.ModelViewSet):
    serializer_class = WatchlistItemSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return WatchlistItem.objects.filter(owner=self.request.user).select_related("symbol")

    def perform_create(self, serializer):
        item = serializer.save(owner=self.request.user)
        # Pull price + news right away for a newly watched symbol.
        enqueue(refresh_symbol, item.symbol_id)
