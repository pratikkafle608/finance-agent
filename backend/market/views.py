from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Symbol, WatchlistItem
from .serializers import NewsItemSerializer, SymbolSerializer, WatchlistItemSerializer
from .services.ingest import ingest_symbol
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
