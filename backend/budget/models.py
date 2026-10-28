import re

from django.conf import settings
from django.db import models

from .services.merchant import merchant_key


class Category(models.Model):
    class Kind(models.TextChoices):
        INCOME = "income", "Income"
        EXPENSE = "expense", "Expense"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.EXPENSE)
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="children")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = ["owner", "parent", "name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class CategorizationRule(models.Model):
    class MatchType(models.TextChoices):
        CONTAINS = "contains", "Contains"
        REGEX = "regex", "Regex"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="categorization_rules"
    )
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="rules")
    match_type = models.CharField(max_length=10, choices=MatchType.choices, default=MatchType.CONTAINS)
    pattern = models.CharField(max_length=255)
    priority = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["priority", "id"]

    def __str__(self):
        return f"{self.pattern} -> {self.category}"

    def matches(self, description: str) -> bool:
        if self.match_type == self.MatchType.REGEX:
            try:
                return re.search(self.pattern, description, re.IGNORECASE) is not None
            except re.error:
                return False
        return self.pattern.lower() in description.lower()


class Transaction(models.Model):
    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        CSV_IMPORT = "csv_import", "CSV Import"
        RECURRING = "recurring", "Recurring"

    class CostType(models.TextChoices):
        """Fixed costs are the same every period (rent, subscriptions);
        variable ones change (groceries, dining)."""

        NONE = "", "Not set"
        FIXED = "fixed", "Fixed"
        VARIABLE = "variable", "Variable"

    class CategorySource(models.TextChoices):
        """How the category got there; only MANUAL choices teach the
        categorizer which category a merchant belongs to."""

        NONE = "", "None"
        MANUAL = "manual", "Set by you"
        RULE = "rule", "Your rule"
        HISTORY = "history", "Same merchant as before"
        KEYWORD = "keyword", "Recognized merchant"
        MODEL = "model", "Predicted"

    account = models.ForeignKey("accounts.Account", on_delete=models.CASCADE, related_name="transactions")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    description = models.CharField(max_length=255)
    merchant = models.CharField(max_length=255, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    category_source = models.CharField(max_length=10, choices=CategorySource.choices, blank=True, default="")
    # Normalized merchant name ("starbucks") shared by all visits to the same place.
    merchant_key = models.CharField(max_length=100, blank=True, db_index=True)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    cost_type = models.CharField(max_length=10, choices=CostType.choices, blank=True, default="")
    recurring = models.ForeignKey(
        "RecurringTransaction", on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    import_hash = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        # NULL import_hash (manual entries) are exempt: SQL treats every NULL
        # as distinct from every other NULL in a unique index, so this only
        # rejects genuine re-imports of the same CSV row.
        unique_together = ["account", "import_hash"]

    def __str__(self):
        return f"{self.date} {self.description} {self.amount}"

    def save(self, *args, **kwargs):
        self.merchant_key = merchant_key(self.description or "")
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "description" in update_fields:
            kwargs["update_fields"] = {*update_fields, "merchant_key"}
        super().save(*args, **kwargs)


class RecurringTransaction(models.Model):
    """A payment that repeats on a schedule; a daily task posts each
    occurrence as a Transaction once its date arrives."""

    class Frequency(models.TextChoices):
        WEEKLY = "weekly", "Weekly"
        BIWEEKLY = "biweekly", "Every two weeks"
        MONTHLY = "monthly", "Monthly"
        YEARLY = "yearly", "Yearly"

    account = models.ForeignKey("accounts.Account", on_delete=models.CASCADE, related_name="recurring_transactions")
    description = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    cost_type = models.CharField(max_length=10, choices=Transaction.CostType.choices, blank=True, default="")
    frequency = models.CharField(max_length=10, choices=Frequency.choices, default=Frequency.MONTHLY)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    # Date of the next occurrence not yet posted.
    next_date = models.DateField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["description", "id"]

    def __str__(self):
        return f"{self.description} {self.amount} {self.frequency}"


class Goal(models.Model):
    """A savings target (emergency fund, vacation, down payment...)."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="goals")
    name = models.CharField(max_length=100)
    target_amount = models.DecimalField(max_digits=12, decimal_places=2)
    saved_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    target_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["target_date", "name"]
        unique_together = ["owner", "name"]

    def __str__(self):
        return f"{self.name}: {self.saved_amount}/{self.target_amount}"


class Budget(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="budgets")
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="budgets")
    month = models.DateField(help_text="First day of the budgeted month")
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["-month"]
        unique_together = ["owner", "category", "month"]

    def __str__(self):
        return f"{self.category} {self.month:%Y-%m}: {self.amount}"
