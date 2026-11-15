import logging

from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from market.tasks import enqueue

from .models import Filing, FilingAlert, TrackedFiler
from .serializers import FilingAlertSerializer, FilingSerializer, TrackedFilerSerializer
from .services import sec
from .tasks import backfill_filer

logger = logging.getLogger(__name__)

MAX_LISTED = 50


class TrackedFilerViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = TrackedFilerSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return TrackedFiler.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        tracked = serializer.save(owner=self.request.user)
        enqueue(backfill_filer, tracked.cik)

    @action(detail=False, methods=["get"])
    def search(self, request):
        """People, funds and companies on EDGAR matching ?q=, to pick one to track."""
        query = (request.query_params.get("q") or "").strip()
        if len(query) < 2:
            return Response({"error": "Type at least 2 characters."}, status=status.HTTP_400_BAD_REQUEST)
        if query.isdigit():
            return Response([{"cik": sec.pad_cik(query), "name": f"CIK {int(query)}"}])
        try:
            return Response(sec.search_entities(query))
        except sec.SecNotConfigured as exc:
            return Response({"error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception:
            logger.warning("EDGAR entity search failed for %r", query, exc_info=True)
            return Response({"error": "EDGAR search is unavailable right now."}, status=status.HTTP_502_BAD_GATEWAY)


class FilingViewSet(viewsets.ReadOnlyModelViewSet):
    """Filings by the people and funds the user tracks, newest first."""

    serializer_class = FilingSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        query = Q(alerts__owner=self.request.user)
        for cik in self.request.user.tracked_filers.values_list("cik", flat=True):
            query |= Q(filer_ciks__contains=cik)
        ids = Filing.objects.filter(query).values("id")
        return Filing.objects.filter(id__in=ids)

    def list(self, request, *args, **kwargs):
        filings = self.get_queryset()[:MAX_LISTED]
        return Response(self.get_serializer(filings, many=True).data)


class FilingAlertViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = FilingAlertSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        alerts = FilingAlert.objects.filter(owner=self.request.user).select_related("filing")
        if self.request.query_params.get("unread") in ("1", "true"):
            alerts = alerts.filter(read_at__isnull=True)
        return alerts

    def list(self, request, *args, **kwargs):
        return Response(self.get_serializer(self.get_queryset()[:MAX_LISTED], many=True).data)

    @action(detail=False, methods=["get"])
    def unread_count(self, request):
        count = FilingAlert.objects.filter(owner=request.user, read_at__isnull=True).count()
        return Response({"unread": count})

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        alert = self.get_object()
        if alert.read_at is None:
            alert.read_at = timezone.now()
            alert.save(update_fields=["read_at"])
        return Response(self.get_serializer(alert).data)

    @action(detail=False, methods=["post"])
    def read_all(self, request):
        marked = FilingAlert.objects.filter(owner=request.user, read_at__isnull=True).update(read_at=timezone.now())
        return Response({"marked": marked})
