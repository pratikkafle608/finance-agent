from django.contrib.auth import authenticate, login, logout
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView


def _user_payload(user):
    if not user.is_authenticated:
        return None
    return {"id": user.id, "username": user.username, "first_name": user.first_name, "is_staff": user.is_staff}


@method_decorator(ensure_csrf_cookie, name="dispatch")
class SessionView(APIView):
    """Current user (or null) for the SPA, also setting the csrftoken cookie
    it must echo back in X-CSRFToken on every unsafe request."""

    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response({"user": _user_payload(request.user)})


# DRF exempts views from CSRF for anonymous users; login still needs it so a
# third-party page can't silently sign the browser into another account.
@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        user = authenticate(
            request, username=request.data.get("username", ""), password=request.data.get("password", "")
        )
        if user is None:
            return Response({"error": "Invalid username or password."}, status=status.HTTP_400_BAD_REQUEST)
        login(request, user)
        return Response({"user": _user_payload(user)})


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        logout(request)
        return Response({"user": None})
