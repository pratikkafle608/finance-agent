from rest_framework.routers import DefaultRouter

from .views import SymbolViewSet, WatchlistItemViewSet

app_name = "market"

router = DefaultRouter()
router.register("symbols", SymbolViewSet, basename="symbol")
router.register("watchlist", WatchlistItemViewSet, basename="watchlist-item")

urlpatterns = router.urls
