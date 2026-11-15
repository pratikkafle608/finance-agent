from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path

from accounts.auth_views import (
    LoginView,
    LogoutView,
    SessionView,
    SignupResendView,
    SignupVerifyView,
    SignupView,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    # Log in / out links for DRF's browsable API.
    path("api-auth/", include("rest_framework.urls")),
    path("api/auth/session/", SessionView.as_view(), name="auth-session"),
    path("api/auth/login/", LoginView.as_view(), name="auth-login"),
    path("api/auth/signup/", SignupView.as_view(), name="auth-signup"),
    path("api/auth/signup/verify/", SignupVerifyView.as_view(), name="auth-signup-verify"),
    path("api/auth/signup/resend/", SignupResendView.as_view(), name="auth-signup-resend"),
    path("api/auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("api/", include("assistant.urls")),
    path("api/accounts/", include("accounts.urls")),
    path("api/budget/", include("budget.urls")),
    path("api/market/", include("market.urls")),
    path("api/filings/", include("filings.urls")),
]

# uvicorn doesn't serve static files the way runserver does; this is a no-op
# unless DEBUG is on, so admin / browsable API pages get their CSS in dev.
urlpatterns += staticfiles_urlpatterns()
