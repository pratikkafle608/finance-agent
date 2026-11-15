from django.contrib import admin

from .models import Filing, FilingAlert, TrackedFiler


@admin.register(TrackedFiler)
class TrackedFilerAdmin(admin.ModelAdmin):
    list_display = ["name", "cik", "owner", "added_at"]
    search_fields = ["name", "cik"]


@admin.register(Filing)
class FilingAdmin(admin.ModelAdmin):
    list_display = ["accession_no", "form", "filed_on", "filer_name", "issuer_name", "issuer_ticker"]
    list_filter = ["form"]
    search_fields = ["accession_no", "filer_name", "issuer_name", "issuer_ticker", "filer_ciks"]


@admin.register(FilingAlert)
class FilingAlertAdmin(admin.ModelAdmin):
    list_display = ["owner", "filing", "created_at", "read_at"]
