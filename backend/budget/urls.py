from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    BudgetViewSet,
    CategorizationRuleViewSet,
    CategoryViewSet,
    GoalViewSet,
    InsightsView,
    TransactionViewSet,
)

app_name = "budget"

router = DefaultRouter()
router.register("categories", CategoryViewSet, basename="category")
router.register("rules", CategorizationRuleViewSet, basename="categorization-rule")
router.register("transactions", TransactionViewSet, basename="transaction")
router.register("budgets", BudgetViewSet, basename="budget")
router.register("goals", GoalViewSet, basename="goal")

urlpatterns = [path("insights/", InsightsView.as_view(), name="insights")] + router.urls
