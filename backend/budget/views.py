from datetime import date, datetime

from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Account

from .models import Budget, Category, CategorizationRule, Goal, Transaction
from .serializers import (
    BudgetSerializer,
    CategorizationRuleSerializer,
    CategorySerializer,
    GoalSerializer,
    TransactionSerializer,
)
from .services.csv_import import import_transactions_csv
from .services.insights import monthly_insights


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

    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser, FormParser])
    def import_csv(self, request):
        account_id = request.data.get("account")
        upload = request.FILES.get("file")
        if not account_id or not upload:
            return Response({"error": "'account' and 'file' are required"}, status=status.HTTP_400_BAD_REQUEST)

        account = Account.objects.filter(id=account_id, owner=request.user).first()
        if account is None:
            return Response({"error": "account not found"}, status=status.HTTP_404_NOT_FOUND)

        result = import_transactions_csv(account, upload)
        return Response(
            {
                "created": result.created,
                "duplicates": result.duplicates,
                "categorized": result.categorized,
                "errors": result.errors,
            }
        )
