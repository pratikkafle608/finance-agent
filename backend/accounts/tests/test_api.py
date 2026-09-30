from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from accounts.models import Account


class AccountApiTests(APITestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice")
        self.bob = get_user_model().objects.create_user("bob")
        self.alice_account = Account.objects.create(owner=self.alice, name="Checking", current_balance=100)
        self.bob_account = Account.objects.create(owner=self.bob, name="Bob's", current_balance=999)

    def test_requires_authentication(self):
        self.assertEqual(self.client.get("/api/accounts/").status_code, 403)

    def test_lists_only_own_accounts(self):
        self.client.force_authenticate(self.alice)
        response = self.client.get("/api/accounts/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([a["name"] for a in response.json()], ["Checking"])

    def test_cannot_read_or_modify_another_users_account(self):
        self.client.force_authenticate(self.alice)
        url = f"/api/accounts/{self.bob_account.id}/"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"current_balance": "0"}).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.bob_account.refresh_from_db()
        self.assertEqual(self.bob_account.current_balance, 999)

    def test_create_assigns_owner_from_request(self):
        self.client.force_authenticate(self.alice)
        response = self.client.post(
            "/api/accounts/", {"name": "Savings", "account_type": "savings", "owner": self.bob.id}, format="json"
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Account.objects.get(id=response.json()["id"]).owner, self.alice)
