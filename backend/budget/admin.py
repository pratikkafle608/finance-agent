from django.contrib import admin

from .models import Budget, Category, CategorizationRule, Goal, Transaction


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "kind", "parent"]
    list_filter = ["kind"]
    search_fields = ["name"]


@admin.register(CategorizationRule)
class CategorizationRuleAdmin(admin.ModelAdmin):
    list_display = ["pattern", "match_type", "category", "owner", "priority", "is_active"]
    list_filter = ["match_type", "is_active"]
    search_fields = ["pattern"]


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ["date", "description", "amount", "account", "category", "source"]
    list_filter = ["source", "category"]
    search_fields = ["description", "merchant"]
    date_hierarchy = "date"


@admin.register(Budget)
class BudgetAdmin(admin.ModelAdmin):
    list_display = ["category", "owner", "month", "amount"]
    list_filter = ["month"]


@admin.register(Goal)
class GoalAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "saved_amount", "target_amount", "target_date"]
    search_fields = ["name"]
