from django.contrib.auth import get_user_model
from django.test import TestCase

from budget.models import CategorizationRule, Category
from budget.services.categorization import categorize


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
        self.rule(self.dining, "chipotle", is_active=False)
        self.assertIsNone(categorize("CHIPOTLE", self.user))

    def test_other_users_rules_are_ignored(self):
        other = get_user_model().objects.create_user("bob")
        other_category = Category.objects.create(owner=other, name="Food")
        CategorizationRule.objects.create(owner=other, category=other_category, pattern="chipotle")
        self.assertIsNone(categorize("CHIPOTLE", self.user))

    def test_no_owner_returns_none(self):
        self.assertIsNone(categorize("anything", None))
