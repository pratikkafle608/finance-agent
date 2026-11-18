import re
import smtplib
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.models import PendingSignup


class AuthApiTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice", password="S3cure-pass!")
        # Real CSRF checks, as the browser SPA experiences them.
        self.client = APIClient(enforce_csrf_checks=True)

    def csrf_token(self):
        response = self.client.get("/api/auth/session/")
        return response.cookies["csrftoken"].value

    def test_session_reports_anonymous_and_sets_csrf_cookie(self):
        response = self.client.get("/api/auth/session/")
        self.assertEqual(response.json(), {"user": None})
        self.assertIn("csrftoken", response.cookies)

    def test_login_then_session_then_logout(self):
        token = self.csrf_token()
        response = self.client.post(
            "/api/auth/login/", {"username": "alice", "password": "S3cure-pass!"}, format="json", HTTP_X_CSRFTOKEN=token
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user"]["username"], "alice")
        self.assertEqual(self.client.get("/api/auth/session/").json()["user"]["username"], "alice")

        token = self.client.cookies["csrftoken"].value  # rotated on login
        self.assertEqual(self.client.post("/api/auth/logout/", HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/session/").json(), {"user": None})

    def test_wrong_password(self):
        token = self.csrf_token()
        response = self.client.post(
            "/api/auth/login/", {"username": "alice", "password": "nope"}, format="json", HTTP_X_CSRFTOKEN=token
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "Invalid username or password."})

    def test_login_requires_csrf_token(self):
        self.csrf_token()
        response = self.client.post("/api/auth/login/", {"username": "alice", "password": "S3cure-pass!"}, format="json")
        self.assertEqual(response.status_code, 403)


def _client():
    client = APIClient(enforce_csrf_checks=True)
    client.get("/api/auth/session/")
    return client


def _post(client, url, data):
    return client.post(url, data, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)


class SignupTests(APITestCase):
    def _post(self, username, password, email=None):
        client = _client()
        email = email if email is not None else f"{username}@example.com" if isinstance(username, str) else "x@example.com"
        return client, _post(client, "/api/auth/signup/", {"username": username, "email": email, "password": password})

    def _code(self):
        return re.search(r"code is (\d{6})", mail.outbox[-1].body).group(1)

    def _verify(self, client, email, code):
        return _post(client, "/api/auth/signup/verify/", {"email": email, "code": code})

    def test_signup_emails_a_code_and_verifying_it_creates_the_user(self):
        client, response = self._post("bob", "S3cure-pass!", "Bob@Example.com ")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"email": "bob@example.com"})
        self.assertEqual(mail.outbox[0].to, ["bob@example.com"])
        self.assertFalse(get_user_model().objects.filter(username="bob").exists())

        response = self._verify(client, "bob@example.com", self._code())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(client.get("/api/auth/session/").json()["user"]["username"], "bob")
        user = get_user_model().objects.get(username="bob")
        self.assertEqual(user.email, "bob@example.com")
        self.assertTrue(user.check_password("S3cure-pass!"))
        self.assertFalse(PendingSignup.objects.exists())

    def test_code_is_stored_hashed(self):
        self._post("bob", "S3cure-pass!")
        pending = PendingSignup.objects.get()
        self.assertNotIn(self._code(), pending.code_hash)
        self.assertNotIn("S3cure-pass!", pending.password_hash)

    def test_wrong_code_then_lockout_after_five_tries(self):
        client, _ = self._post("bob", "S3cure-pass!")
        code = self._code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.assertEqual(self._verify(client, "bob@example.com", wrong).json(), {"error": "That code isn't right."})
        response = self._verify(client, "bob@example.com", code)
        self.assertEqual(response.json(), {"error": "Too many wrong codes. Send a new one."})
        self.assertFalse(get_user_model().objects.filter(username="bob").exists())

    def test_malformed_codes_are_rejected(self):
        client, _ = self._post("bob", "S3cure-pass!")
        for code in ["", "12345", "1234567", "abcdef", None, 123456]:
            with self.subTest(code=code):
                self.assertEqual(self._verify(client, "bob@example.com", code).status_code, 400)

    def test_expired_code(self):
        client, _ = self._post("bob", "S3cure-pass!")
        PendingSignup.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self._verify(client, "bob@example.com", self._code())
        self.assertEqual(response.json(), {"error": "That code has expired. Send a new one."})

    def test_unknown_email(self):
        response = self._verify(_client(), "nobody@example.com", "123456")
        self.assertEqual(response.status_code, 400)

    def test_resend_sends_a_new_code_after_the_cooldown(self):
        client, _ = self._post("bob", "S3cure-pass!")
        first = self._code()
        response = _post(client, "/api/auth/signup/resend/", {"email": "bob@example.com"})
        self.assertEqual(response.status_code, 429)

        PendingSignup.objects.update(sent_at=timezone.now() - timedelta(seconds=61), attempts=5)
        response = _post(client, "/api/auth/signup/resend/", {"email": "bob@example.com"})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(len(mail.outbox), 2)
        second = self._code()
        if first != second:
            self.assertEqual(self._verify(client, "bob@example.com", first).status_code, 400)
        self.assertEqual(self._verify(client, "bob@example.com", second).status_code, 201)

    def test_signing_up_again_is_rate_limited(self):
        self._post("bob", "S3cure-pass!")
        self.assertEqual(self._post("bob", "S3cure-pass!")[1].status_code, 429)
        self.assertEqual(len(mail.outbox), 1)

    def test_mail_failure_saves_nothing(self):
        with mock.patch("accounts.auth_views.send_mail", side_effect=smtplib.SMTPException("down")),                 self.assertLogs("accounts.auth_views", "ERROR") as logs:
            response = self._post("bob", "S3cure-pass!")[1]
        self.assertEqual(response.status_code, 502)
        self.assertIn("down", logs.output[0])
        self.assertFalse(PendingSignup.objects.exists())

    def test_username_taken_while_waiting_for_the_code(self):
        client, _ = self._post("bob", "S3cure-pass!")
        get_user_model().objects.create_user("BOB", password="S3cure-pass!")
        response = self._verify(client, "bob@example.com", self._code())
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PendingSignup.objects.exists())

    def test_signup_rejects_duplicate_username_or_email_and_weak_password(self):
        get_user_model().objects.create_user("bob", email="bob@example.com", password="S3cure-pass!")
        self.assertEqual(self._post("BOB", "S3cure-pass!", "new@example.com")[1].json(), {"error": "That username is taken."})
        self.assertEqual(self._post("carl", "S3cure-pass!", "BOB@example.com")[1].json(),
                         {"error": "That email is already in use."})
        self.assertEqual(self._post("carol", "123")[1].status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_signup_rejects_badly_formed_emails(self):
        for email in ["", "bob", "bob@", "@example.com", "bob example@x.com", "a" * 250 + "@x.com", ["b@x.com"], 5]:
            with self.subTest(email=email):
                self.assertEqual(self._post("bob", "S3cure-pass!", email)[1].status_code, 400)
        self.assertFalse(PendingSignup.objects.exists())

    def test_signup_rejects_badly_formed_usernames(self):
        for username in ["", "ab", "a" * 31, "bob' OR '1'='1", "bob; DROP TABLE auth_user;--", "_bob", "bob smith",
                         "bob@example.com", ["bob"], 123]:
            with self.subTest(username=username):
                self.assertEqual(self._post(username, "S3cure-pass!")[1].status_code, 400)
        self.assertFalse(PendingSignup.objects.exists())

    def test_signup_accepts_allowed_username_characters(self):
        self.assertEqual(self._post("bob.smith_2-x", "S3cure-pass!")[1].status_code, 202)

    def test_signup_rejects_badly_formed_passwords(self):
        for password in ["short1!", "x" * 129 + "A1!", "S3cure\x00pass!", "         ", ["S3cure-pass!"], None]:
            with self.subTest(password=password):
                self.assertEqual(self._post("dave", password)[1].status_code, 400)
        self.assertFalse(PendingSignup.objects.exists())

    def test_password_may_use_any_printable_characters(self):
        client, response = self._post("erin", "pässwörd ' \" ; -- 😀")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self._verify(client, "erin@example.com", self._code()).status_code, 201)
        self.assertTrue(get_user_model().objects.get(username="erin").check_password("pässwörd ' \" ; -- 😀"))


class LoginFormatTests(APITestCase):
    def _login(self, username, password):
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/auth/session/")
        token = client.cookies["csrftoken"].value
        return client.post(
            "/api/auth/login/", {"username": username, "password": password}, format="json", HTTP_X_CSRFTOKEN=token
        )

    def test_malformed_login_gets_the_generic_error(self):
        get_user_model().objects.create_user("alice", password="S3cure-pass!")
        for username, password in [("alice' --", "x"), (["alice"], "S3cure-pass!"), ("alice", "x" * 200),
                                   ("ali\x00ce", "S3cure-pass!")]:
            with self.subTest(username=username):
                response = self._login(username, password)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "Invalid username or password."})

    def test_existing_user_outside_the_new_format_can_still_log_in(self):
        get_user_model().objects.create_user("old@user", password="S3cure-pass!")
        self.assertEqual(self._login("old@user", "S3cure-pass!").status_code, 200)
