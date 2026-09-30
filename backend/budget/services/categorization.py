from ..models import CategorizationRule


def categorize(description: str, owner):
    if not owner:
        return None
    rules = CategorizationRule.objects.filter(owner=owner, is_active=True).select_related("category")
    for rule in rules:
        if rule.matches(description):
            return rule.category
    return None
