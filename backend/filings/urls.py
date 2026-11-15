from rest_framework.routers import DefaultRouter

from .views import FilingAlertViewSet, FilingViewSet, TrackedFilerViewSet

app_name = "filings"

router = DefaultRouter()
router.register("tracked", TrackedFilerViewSet, basename="tracked-filer")
router.register("alerts", FilingAlertViewSet, basename="filing-alert")
router.register("filings", FilingViewSet, basename="filing")

urlpatterns = router.urls
