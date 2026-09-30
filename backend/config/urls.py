from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("assistant.urls")),
    path("api/accounts/", include("accounts.urls")),
    path("api/budget/", include("budget.urls")),
    path("api/market/", include("market.urls")),
]
