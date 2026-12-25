from datetime import date, datetime

from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Account

from .models import Budget, Category, CategorizationRule, Goal, RecurringTransaction, Transaction
from .serializers import (
    BudgetSerializer,
    CategorizationRuleSerializer,
    CategorySerializer,
    GoalSerializer,
    TransactionSerializer,
)
from .services.categorization import Categorizer, apply_to_similar, auto_categorize
from .services.csv_import import import_transactions_csv
from .services.insights import monthly_insights
from .services.recurring import classify_cost, post_due


class CategoryViewSet(viewsets.ModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Category.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class CategorizationRuleViewSet(viewsets.ModelViewSet):
    serializer_class = CategorizationRuleSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return CategorizationRule.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class BudgetViewSet(viewsets.ModelViewSet):
    serializer_class = BudgetSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Budget.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class GoalViewSet(viewsets.ModelViewSet):
    serializer_class = GoalSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Goal.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class InsightsView(APIView):
    """GET ?month=YYYY-MM (default: current month) -> spending dashboard data."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        raw = request.query_params.get("month")
        if raw:
            try:
                month = datetime.strptime(raw, "%Y-%m").date()
            except ValueError:
                return Response({"error": "month must look like 2026-09"}, status=status.HTTP_400_BAD_REQUEST)
        else:
            month = date.today()
        return Response(monthly_insights(request.user, month))


class TransactionViewSet(viewsets.ModelViewSet):
    serializer_class = TransactionSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = Transaction.objects.filter(account__owner=self.request.user).select_related(
            "account", "category"
        )
        params = self.request.query_params
        account_id = params.get("account")
        category_id = params.get("category")
        date_from = params.get("date_from")
        date_to = params.get("date_to")
        if account_id:
            queryset = queryset.filter(account_id=account_id)
        if category_id:
            queryset = queryset.filter(category_id=category_id)
        if date_from:
            queryset = queryset.filter(date__gte=date_from)
        if date_to:
            queryset = queryset.filter(date__lte=date_to)
        return queryset

    def create(self, request, *args, **kwargs):
        """A normal create, except that "frequency" can make the entry a
        recurring payment: "" lets the kind of cost decide (rent and
        subscriptions repeat monthly, groceries don't), "once" (the default)
        never repeats, weekly/biweekly/monthly/yearly set the schedule."""
        frequency = request.data.get("frequency", "once")
        if frequency not in ("", "once", *RecurringTransaction.Frequency.values):
            return Response({"frequency": ["Unknown frequency."]}, status=status.HTTP_400_BAD_REQUEST)
        if frequency == "once":
            return super().create(request, *args, **kwargs)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        category = data.get("category") or Categorizer(request.user).suggest(
            data.get("description", ""), data.get("amount")
        ).category
        expense = data["amount"] < 0
        cost_type, chosen = classify_cost(
            category.name if category else None, data.get("description", ""), frequency or None, False
        )
        if not chosen:
            # Auto found nothing that repeats: save it as a single payment.
            return super().create(request, *args, **kwargs)
        recurring = RecurringTransaction.objects.create(
            account=data["account"], description=data["description"], amount=data["amount"], category=category,
            cost_type=data.get("cost_type") or (cost_type if expense else ""), frequency=chosen,
            start_date=data["date"], next_date=data["date"],
        )
        post_due(recurring)
        first = recurring.transactions.order_by("date", "id").first()
        if first is None:  # starts in the future: nothing posted yet
            return Response({"recurring": recurring.id, "next_date": recurring.next_date}, status=status.HTTP_201_CREATED)
        return Response(self.get_serializer(first).data, status=status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        data = serializer.validated_data
        extra = {}
        if not data.get("cost_type") and data["amount"] < 0:
            category = data.get("category") or Categorizer(self.request.user).suggest(
                data.get("description", ""), data.get("amount")
            ).category
            extra["cost_type"] = classify_cost(category.name if category else None, data.get("description", ""), None, True)[0]
        if data.get("category"):
            serializer.save(category_source=Transaction.CategorySource.MANUAL, **extra)
            return
        suggestion = Categorizer(self.request.user).suggest(data.get("description", ""), data.get("amount"))
        serializer.save(category=suggestion.category, category_source=suggestion.source, **extra)

    def perform_update(self, serializer):
        if "category" not in serializer.validated_data:
            serializer.save()
            return
        transaction = serializer.save(category_source=Transaction.CategorySource.MANUAL)
        apply_to_similar(transaction)

    @action(detail=False, methods=["post"])
    def auto_categorize(self, request):
        """Categorizes uncategorized transactions; with {"recheck": true} also
        re-evaluates ones categorized automatically before."""
        return Response(auto_categorize(request.user, recheck_automatic=bool(request.data.get("recheck"))))

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def import_csv(self, request):
        account_id = request.data.get("account")
        upload = request.FILES.get("file")
        if not account_id or not upload:
            return Response({"error": "'account' and 'file' are required"}, status=status.HTTP_400_BAD_REQUEST)

        account = None
        if str(account_id).isdecimal():
            account = Account.objects.filter(id=account_id, owner=request.user).first()
        if account is None:
            return Response({"error": "account not found"}, status=status.HTTP_404_NOT_FOUND)

        result = import_transactions_csv(account, upload)
        return Response(
            {
                "created": result.created,
                "duplicates": result.duplicates,
                "categorized": result.categorized,
                "skipped": result.skipped,
                "errors": result.errors,
                "columns": result.columns,
            }
        )
