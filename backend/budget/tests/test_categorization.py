from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from accounts.models import Account
from budget.models import CategorizationRule, Category, Transaction
from budget.services.categorization import (
    Categorizer,
    apply_to_similar,
    auto_categorize,
    catalog_match,
    categorize,
)
from budget.services.merchant import merchant_key


class CategorizationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.dining = Category.objects.create(owner=self.user, name="Dining")
        self.coffee = Category.objects.create(owner=self.user, name="Coffee")

    def rule(self, category, pattern, **kwargs):
        return CategorizationRule.objects.create(owner=self.user, category=category, pattern=pattern, **kwargs)

    def test_contains_match_is_case_insensitive(self):
        self.rule(self.dining, "Chipotle")
        self.assertEqual(categorize("CHIPOTLE 1234 AUSTIN TX", self.user), self.dining)

    def test_regex_match(self):
        self.rule(self.coffee, r"starbucks|dunkin", match_type=CategorizationRule.MatchType.REGEX)
        self.assertEqual(categorize("DUNKIN #332", self.user), self.coffee)

    def test_invalid_regex_never_matches_instead_of_raising(self):
        self.rule(self.coffee, "(unclosed", match_type=CategorizationRule.MatchType.REGEX)
        self.assertIsNone(categorize("(unclosed paren", self.user))

    def test_lowest_priority_number_wins(self):
        self.rule(self.dining, "starbucks", priority=50)
        self.rule(self.coffee, "starbucks", priority=10)
        self.assertEqual(categorize("STARBUCKS", self.user), self.coffee)

    def test_inactive_rules_are_ignored(self):
        self.rule(self.dining, "zorblax", is_active=False)
        self.assertIsNone(categorize("ZORBLAX", self.user))

    def test_other_users_rules_are_ignored(self):
        other = get_user_model().objects.create_user("bob")
        other_category = Category.objects.create(owner=other, name="Food")
        CategorizationRule.objects.create(owner=other, category=other_category, pattern="zorblax")
        self.assertIsNone(categorize("ZORBLAX", self.user))

    def test_no_owner_returns_none(self):
        self.assertIsNone(categorize("anything", None))


class MerchantKeyTests(SimpleTestCase):
    def test_visits_to_the_same_merchant_share_a_key(self):
        cases = {
            "STARBUCKS #5512 SEATTLE WA": "starbucks",
            "STARBUCKS #881 AUSTIN TX": "starbucks",
            "POS 4411 SQ *BLUE BOTTLE": "blue bottle",
            "UPI-SWIGGY-8812@ybl": "swiggy",
            "AMZN Mktp US*2K4L19": "amzn mktp",
            "NETFLIX.COM": "netflix",
            "WHOLE FOODS MARKET #123": "whole foods market",
        }
        for description, key in cases.items():
            with self.subTest(description=description):
                self.assertEqual(merchant_key(description), key)

    def test_city_and_state_are_dropped_even_when_run_together(self):
        cases = {
            "SQ *MERCADO LA FETexarkanaTX": "mercado la fe",
            "COLIMAS MEXICAN FOODTEXARKANATX": "colimas mexican food",
            "INDIA BAZAAR PLANO Plano TX": "india bazaar",
            "INDIA BAZAAR MCKINNEY MCKINNEY TX": "india bazaar",
            "aliexpressSan MateoCA": "aliexpress",
            "aliexpress Wilmington DE": "aliexpress",
            "TST*LOCAL HABIT COFFEENashTX": "local habit coffee",
            "PRINCE PARKER & ASSOCISALT LAKE CITUT": "prince parker associ",
            "OW *joyagoo.comCOVENTRYGBR": "joyagoo",
        }
        for description, key in cases.items():
            with self.subTest(description=description):
                self.assertEqual(merchant_key(description), key)

    def test_unknown_or_unattached_places_are_left_alone(self):
        cases = {
            # BELL is a California city, but here it's part of the name, not the city field.
            "DD *DOORDASH TACOBELL8559731040CA": "doordash tacobell",
            "CITY OF TEXARKANA TX": "city of texarkana",
        }
        for description, key in cases.items():
            with self.subTest(description=description):
                self.assertEqual(merchant_key(description), key)


class CatalogTests(SimpleTestCase):
    def test_longest_keyword_wins(self):
        self.assertEqual(catalog_match("UBER EATS 8812").name, "Dining")
        self.assertEqual(catalog_match("UBER TRIP HELP.UBER.COM").name, "Transportation")
        self.assertEqual(catalog_match("AMAZON PRIME VIDEO").name, "Subscriptions & Entertainment")

    def test_income_keywords_need_money_coming_in(self):
        self.assertEqual(catalog_match("MOBILE DEPOSIT", Decimal("50")).name, "Income")
        self.assertIsNone(catalog_match("MOBILE DEPOSIT", Decimal("-50")))

    def test_typos_and_truncation_still_match(self):
        self.assertEqual(catalog_match("STARBCKS 1182").name, "Dining")
        self.assertEqual(catalog_match("WALGREEN 0042").name, "Health & Fitness")

    def test_unknown_and_partial_words_do_not_match(self):
        self.assertIsNone(catalog_match("ZORBLAX LLC"))
        # Contains "bar" (Dining), but not as a word.
        self.assertEqual(catalog_match("BARBER SHOP").name, "Personal Care")


class CategorizerTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("carol")
        self.account = Account.objects.create(owner=self.user, name="Checking")

    def tx(self, description, amount="-10", category=None, source=""):
        return Transaction.objects.create(
            account=self.account,
            date=date(2026, 9, 1),
            description=description,
            amount=Decimal(amount),
            category=category,
            category_source=source,
        )

    def test_catalog_creates_the_default_category_once(self):
        first = categorize("NETFLIX.COM", self.user)
        self.assertEqual((first.name, first.kind), ("Subscriptions & Entertainment", "expense"))
        self.assertEqual(categorize("SPOTIFY P1234", self.user), first)
        self.assertEqual(Category.objects.filter(owner=self.user).count(), 1)

    def test_catalog_reuses_the_users_own_name_for_a_category(self):
        food = Category.objects.create(owner=self.user, name="Food & Drink")
        self.assertEqual(categorize("CHIPOTLE 1234", self.user), food)

    def test_manual_history_beats_the_catalog_and_matches_fuzzily(self):
        coffee = Category.objects.create(owner=self.user, name="Coffee")
        self.tx("STARBUCKS #5512 SEATTLE WA", category=coffee, source="manual")
        suggestion = Categorizer(self.user).suggest("STARBUCKS #881 AUSTIN TX")
        self.assertEqual((suggestion.category, suggestion.source), (coffee, "history"))
        self.assertEqual(Categorizer(self.user).suggest("STARBUCK #12").category, coffee)

    def test_model_learns_merchants_no_catalog_knows(self):
        hobby = Category.objects.create(owner=self.user, name="Woodworking")
        pets = Category.objects.create(owner=self.user, name="Pets")
        for i in range(6):
            self.tx(f"ROCKLER WOODWORKING HARDWARE {i}", category=hobby, source="manual")
            self.tx(f"PETCO ANIMAL SUPPLIES {i}", category=pets, source="manual")
        suggestion = Categorizer(self.user).suggest("WOODCRAFT WOODWORKING SUPPLY 77")
        self.assertEqual((suggestion.category, suggestion.source), (hobby, "model"))
        # Something resembling neither is left alone rather than forced into one.
        self.assertIsNone(Categorizer(self.user).suggest("ZORBLAX LLC").category)

    def test_model_stays_quiet_without_enough_examples(self):
        hobby = Category.objects.create(owner=self.user, name="Woodworking")
        self.tx("ROCKLER WOODWORKING", category=hobby, source="manual")
        self.assertIsNone(categorize("WOODCRAFT WOODWORKING SUPPLY", self.user))

    def test_model_does_not_learn_from_keyword_guesses(self):
        dining = Category.objects.create(owner=self.user, name="Dining")
        shopping = Category.objects.create(owner=self.user, name="Shopping")
        # Like real data: the user eats out at home and shops online.
        for i in range(8):
            self.tx(f"TACO BELL {i} TEXARKANA TX", category=dining, source="keyword")
            self.tx(f"AMAZON MKTPL*{i} SEATTLE WA", category=shopping, source="keyword")
        self.assertIsNone(Categorizer(self.user).suggest("ZORBLAX LLC TEXARKANA TX").category)

    def test_apply_to_similar_leaves_manual_choices_alone(self):
        coffee = Category.objects.create(owner=self.user, name="Coffee")
        treats = Category.objects.create(owner=self.user, name="Treats")
        edited = self.tx("STARBUCKS #1 SEATTLE", category=coffee, source="manual")
        automatic = self.tx("STARBUCKS #2 AUSTIN", source="keyword")
        uncategorized = self.tx("STARBUCKS #3 DENVER")
        chosen = self.tx("STARBUCKS #4 BOSTON", category=treats, source="manual")
        self.assertEqual(apply_to_similar(edited), 2)
        for transaction, category in [(automatic, coffee), (uncategorized, coffee), (chosen, treats)]:
            transaction.refresh_from_db()
            self.assertEqual(transaction.category, category)

    def test_auto_categorize_fills_gaps_and_can_recheck_automatic_ones(self):
        netflix = self.tx("NETFLIX.COM")
        unknown = self.tx("ZORBLAX LLC")
        self.assertEqual(auto_categorize(self.user), {"checked": 2, "categorized": 1})
        netflix.refresh_from_db()
        self.assertEqual(netflix.category_source, "keyword")
        self.assertIsNone(Transaction.objects.get(pk=unknown.pk).category)
        self.assertEqual(auto_categorize(self.user, recheck_automatic=True)["checked"], 2)


class CategorizationApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("dave")
        self.account = Account.objects.create(owner=self.user, name="Checking")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create(self, description, day=1):
        return Transaction.objects.create(
            account=self.account, date=date(2026, 9, day), description=description, amount=Decimal("-5")
        )

    def test_manual_edit_is_marked_and_spreads_to_the_same_merchant(self):
        coffee = Category.objects.create(owner=self.user, name="Coffee")
        first, second = self.create("STARBUCKS #1", 1), self.create("STARBUCKS #2", 2)
        response = self.client.patch(f"/api/budget/transactions/{first.id}/", {"category": coffee.id}, format="json")
        self.assertEqual(response.json()["category_source"], "manual")
        second.refresh_from_db()
        self.assertEqual((second.category, second.category_source), (coffee, "history"))

    def test_new_transactions_without_a_category_are_categorized(self):
        response = self.client.post(
            "/api/budget/transactions/",
            {"account": self.account.id, "date": "2026-09-01", "description": "SHELL OIL 5741", "amount": "-40"},
            format="json",
        )
        self.assertEqual(response.json()["category_source"], "keyword")

    def test_auto_categorize_endpoint(self):
        self.create("LYFT RIDE")
        response = self.client.post("/api/budget/transactions/auto_categorize/", {}, format="json")
        self.assertEqual(response.json(), {"checked": 1, "categorized": 1})
