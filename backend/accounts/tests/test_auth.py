from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase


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


class SignupTests(APITestCase):
    def _post(self, username, password):
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/auth/session/")
        token = client.cookies["csrftoken"].value
        return client, client.post(
            "/api/auth/signup/", {"username": username, "password": password}, format="json", HTTP_X_CSRFTOKEN=token
        )

    def test_signup_creates_user_and_logs_in(self):
        client, response = self._post("bob", "S3cure-pass!")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(client.get("/api/auth/session/").json()["user"]["username"], "bob")

    def test_signup_rejects_duplicate_and_weak_password(self):
        self._post("bob", "S3cure-pass!")
        self.assertEqual(self._post("BOB", "S3cure-pass!")[1].status_code, 400)
        self.assertEqual(self._post("carol", "123")[1].status_code, 400)
