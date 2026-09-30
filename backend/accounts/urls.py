from rest_framework.routers import DefaultRouter

from .views import AccountViewSet

app_name = "accounts"

router = DefaultRouter()
router.register("", AccountViewSet, basename="account")

urlpatterns = router.urls
