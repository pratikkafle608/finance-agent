import re

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView


USERNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,29}")
PASSWORD_MIN_LENGTH = 8
# Hashing a huge password is slow work an attacker could make the server do.
PASSWORD_MAX_LENGTH = 128
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def username_error(username) -> str | None:
    """Why a new username is unacceptable, or None. 3-30 characters: letters,
    digits and . _ - (not first)."""
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        return "Usernames are 3-30 characters: letters, numbers, dots, dashes and underscores, starting with a letter or number."
    return None


def password_error(password) -> str | None:
    """Why a password's format is unacceptable, or None. Any printable
    character is allowed (a narrow alphabet would only make it weaker);
    Django's validators then judge its strength."""
    if not isinstance(password, str) or not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        return f"Passwords are {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters."
    if _CONTROL_CHARS.search(password) or not password.strip():
        return "Passwords can't contain control characters or be only spaces."
    return None


def _plausible_login(username, password) -> bool:
    """Login only rejects input no account could have, so users created
    before these rules (or in the admin) can still sign in."""
    return (
        isinstance(username, str)
        and isinstance(password, str)
        and 0 < len(username) <= 150
        and 0 < len(password) <= PASSWORD_MAX_LENGTH
        and not _CONTROL_CHARS.search(username + password)
    )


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
        username, password = request.data.get("username", ""), request.data.get("password", "")
        # Same reply as a wrong password, so the check reveals nothing.
        user = authenticate(request, username=username, password=password) if _plausible_login(username, password) else None
        if user is None:
            return Response({"error": "Invalid username or password."}, status=status.HTTP_400_BAD_REQUEST)
        login(request, user)
        return Response({"user": _user_payload(user)})


@method_decorator(csrf_protect, name="dispatch")
class SignupView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        User = get_user_model()
        username = request.data.get("username", "")
        username = username.strip() if isinstance(username, str) else username
        password = request.data.get("password", "")
        if error := username_error(username) or password_error(password):
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username__iexact=username).exists():
            return Response({"error": "That username is taken."}, status=status.HTTP_400_BAD_REQUEST)
        candidate = User(username=username)
        try:
            validate_password(password, candidate)
        except ValidationError as exc:
            return Response({"error": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        candidate.set_password(password)
        candidate.save()
        login(request, candidate, backend="django.contrib.auth.backends.ModelBackend")
        return Response({"user": _user_payload(candidate)}, status=status.HTTP_201_CREATED)


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        logout(request)
        return Response({"user": None})
