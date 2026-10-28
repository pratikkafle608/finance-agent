from rest_framework import serializers

from .models import Budget, Category, CategorizationRule, Goal, Transaction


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
        fields = [
            "id",
            "account",
            "date",
            "time",
            "description",
            "merchant",
            "amount",
            "category",
            "category_source",
            "source",
            "cost_type",
            "recurring",
            "created_at",
        ]
        read_only_fields = ["id", "category_source", "source", "recurring", "created_at"]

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


class GoalSerializer(serializers.ModelSerializer):
    progress_percent = serializers.SerializerMethodField()

    class Meta:
        model = Goal
        fields = ["id", "name", "target_amount", "saved_amount", "target_date", "progress_percent", "created_at"]
        read_only_fields = ["id", "progress_percent", "created_at"]

    def get_progress_percent(self, goal):
        if not goal.target_amount:
            return 0.0
        return round(min(float(goal.saved_amount / goal.target_amount) * 100, 100.0), 1)

    def validate_target_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Target must be greater than zero.")
        return value

    def validate(self, attrs):
        # unique_together includes owner, which the client doesn't send.
        name = attrs.get("name")
        if name:
            duplicate = Goal.objects.filter(owner=self.context["request"].user, name=name)
            if self.instance is not None:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise serializers.ValidationError({"name": "You already have a goal with this name."})
        return attrs


class BudgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = Budget
        fields = ["id", "category", "month", "amount"]
        read_only_fields = ["id"]

    def validate_category(self, category):
        if category.owner_id != self.context["request"].user.id:
            raise serializers.ValidationError("Category not found.")
        return category
