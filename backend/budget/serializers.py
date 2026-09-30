from rest_framework import serializers

from .models import Budget, Category, CategorizationRule, Transaction


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "kind", "parent", "created_at"]
        read_only_fields = ["id", "created_at"]


class CategorizationRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategorizationRule
        fields = ["id", "category", "match_type", "pattern", "priority", "is_active", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_category(self, category):
        if category.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("Category not found.")
        return category


class TransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transaction
        fields = ["id", "account", "date", "description", "merchant", "amount", "category", "source", "created_at"]
        read_only_fields = ["id", "source", "created_at"]

    def validate_account(self, account):
        if account.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("Account not found.")
        return account

    def validate_category(self, category):
        if category is None:
            return category
        if category.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("Category not found.")
        return category


class BudgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Budget
        fields = ["id", "category", "month", "amount"]
        read_only_fields = ["id"]

    def validate_category(self, category):
        if category.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("Category not found.")
        return category
