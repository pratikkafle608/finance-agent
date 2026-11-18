import logging
import re
import secrets
import smtplib
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PendingSignup


logger = logging.getLogger(__name__)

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


def email_error(email) -> str | None:
    """Why an email address is unacceptable, or None."""
    try:
        if not isinstance(email, str) or len(email) > 254:
            raise ValidationError("too long")
        validate_email(email)
    except ValidationError:
        return "Enter a valid email address."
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


CODE_LIFETIME = timedelta(minutes=10)
MAX_CODE_ATTEMPTS = 5
RESEND_COOLDOWN = timedelta(seconds=60)

_NO_PENDING = "No signup is waiting for that email. Sign up again."
_SEND_FAILED = "We couldn't send the verification email. Try again in a few minutes."
_COOLDOWN = "A code was just sent. Wait a minute before asking for another."


def _normalized_email(raw):
    return raw.strip().lower() if isinstance(raw, str) else raw


def _code_hash(email: str, code: str) -> str:
    # Keyed with SECRET_KEY, so a leaked table doesn't give away live codes.
    return salted_hmac("accounts.signup-code", f"{email}:{code}").hexdigest()


def _cooling_down(pending: PendingSignup | None) -> bool:
    return pending is not None and timezone.now() - pending.sent_at < RESEND_COOLDOWN


def _send_code(pending: PendingSignup) -> bool:
    """Emails a fresh 6-digit code and saves it on the pending signup.
    False (nothing saved) if the mail server refused or couldn't be reached."""
    code = f"{secrets.randbelow(10**6):06d}"
    minutes = int(CODE_LIFETIME.total_seconds() // 60)
    try:
        send_mail(
            "Your Selfonomics verification code",
            f"Hi {pending.username},\n\nYour verification code is {code}. It expires in {minutes} minutes.\n\n"
            "If you didn't sign up for Selfonomics, you can ignore this email.",
            settings.DEFAULT_FROM_EMAIL,
            [pending.email],
        )
    except (smtplib.SMTPException, OSError):
        # Gmail closes the connection after rejecting a login, so a bad app
        # password often shows up here as SMTPServerDisconnected, not a 535.
        logger.exception("Couldn't send the signup code via %s:%s as %r",
                         settings.EMAIL_HOST, settings.EMAIL_PORT, settings.EMAIL_HOST_USER)
        return False
    now = timezone.now()
    pending.code_hash = _code_hash(pending.email, code)
    pending.attempts = 0
    pending.sent_at = now
    pending.expires_at = now + CODE_LIFETIME
    pending.save()
    return True


@method_decorator(csrf_protect, name="dispatch")
class SignupView(APIView):
    """Checks the details and emails a 6-digit code; SignupVerifyView
    creates the account once the code comes back."""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        User = get_user_model()
        username = request.data.get("username", "")
        username = username.strip() if isinstance(username, str) else username
        email = _normalized_email(request.data.get("email", ""))
        password = request.data.get("password", "")
        if error := username_error(username) or email_error(email) or password_error(password):
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username__iexact=username).exists():
            return Response({"error": "That username is taken."}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(email__iexact=email).exists():
            return Response({"error": "That email is already in use."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(password, User(username=username, email=email))
        except ValidationError as exc:
            return Response({"error": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        pending = PendingSignup.objects.filter(email=email).first()
        if _cooling_down(pending):
            return Response({"error": _COOLDOWN}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        pending = pending or PendingSignup(email=email)
        pending.username = username
        pending.password_hash = make_password(password)
        if not _send_code(pending):
            return Response({"error": _SEND_FAILED}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"email": email}, status=status.HTTP_202_ACCEPTED)


@method_decorator(csrf_protect, name="dispatch")
class SignupResendView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        pending = PendingSignup.objects.filter(email=_normalized_email(request.data.get("email", ""))).first()
        if pending is None:
            return Response({"error": _NO_PENDING}, status=status.HTTP_400_BAD_REQUEST)
        if _cooling_down(pending):
            return Response({"error": _COOLDOWN}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        if not _send_code(pending):
            return Response({"error": _SEND_FAILED}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"email": pending.email}, status=status.HTTP_202_ACCEPTED)


@method_decorator(csrf_protect, name="dispatch")
class SignupVerifyView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        User = get_user_model()
        email = _normalized_email(request.data.get("email", ""))
        code = request.data.get("code", "")
        code = code.strip() if isinstance(code, str) else ""
        pending = PendingSignup.objects.filter(email=email).first() if isinstance(email, str) else None
        if pending is None:
            return Response({"error": _NO_PENDING}, status=status.HTTP_400_BAD_REQUEST)
        if timezone.now() >= pending.expires_at:
            return Response({"error": "That code has expired. Send a new one."}, status=status.HTTP_400_BAD_REQUEST)
        if pending.attempts >= MAX_CODE_ATTEMPTS:
            return Response({"error": "Too many wrong codes. Send a new one."}, status=status.HTTP_400_BAD_REQUEST)
        if not (len(code) == 6 and code.isdigit() and constant_time_compare(pending.code_hash, _code_hash(email, code))):
            pending.attempts += 1
            pending.save(update_fields=["attempts"])
            return Response({"error": "That code isn't right."}, status=status.HTTP_400_BAD_REQUEST)
        # Someone may have taken the username or email since the code went out.
        if User.objects.filter(username__iexact=pending.username).exists():
            pending.delete()
            return Response({"error": "That username was taken in the meantime. Sign up again."},
                            status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(email__iexact=email).exists():
            pending.delete()
            return Response({"error": "That email is already in use."}, status=status.HTTP_400_BAD_REQUEST)
        user = User.objects.create(username=pending.username, email=email, password=pending.password_hash)
        pending.delete()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return Response({"user": _user_payload(user)}, status=status.HTTP_201_CREATED)


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        logout(request)
        return Response({"user": None})
