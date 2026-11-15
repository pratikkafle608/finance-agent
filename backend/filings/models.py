from django.conf import settings
from django.db import models


class TrackedFiler(models.Model):
    """A person or fund (by SEC CIK) a user wants alerts for."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tracked_filers")
    cik = models.CharField(max_length=10)
    name = models.CharField(max_length=200)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = ["owner", "cik"]

    def __str__(self):
        return f"{self.owner} tracking {self.name} ({self.cik})"


class Filing(models.Model):
    """A Form 4 or Schedule 13D. Shared by every user: filings are public."""

    accession_no = models.CharField(max_length=20, unique=True)
    form = models.CharField(max_length=20)
    filed_on = models.DateField(null=True, blank=True)
    filer_name = models.CharField(max_length=300, blank=True)
    # Comma-separated CIKs of everyone who made the filing (a 13D often has
    # several: the fund, its general partner, the billionaire behind it).
    filer_ciks = models.CharField(max_length=300, blank=True)
    issuer_name = models.CharField(max_length=200, blank=True)
    issuer_cik = models.CharField(max_length=10, blank=True)
    issuer_ticker = models.CharField(max_length=20, blank=True, db_index=True)
    url = models.URLField(max_length=500)
    # Plain sentences built from the parsed filing; empty until parsed.
    facts = models.JSONField(default=list, blank=True)
    parsed_at = models.DateTimeField(null=True, blank=True)
    # Failed parses; capped so one odd filing isn't retried forever.
    parse_attempts = models.PositiveSmallIntegerField(default=0)
    detected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-filed_on", "-detected_at"]

    def __str__(self):
        return f"{self.form} {self.accession_no}"

    @property
    def cik_list(self) -> list[str]:
        return [cik for cik in self.filer_ciks.split(",") if cik]

    @property
    def title(self) -> str:
        about = self.issuer_name + (f" ({self.issuer_ticker})" if self.issuer_ticker else "")
        when = f" filed {self.filed_on.isoformat()}" if self.filed_on else ""
        return f"{self.form}{when} by {self.filer_name or 'unknown filer'}" + (f" - {about}" if about else "")


class FilingAlert(models.Model):
    """A new filing by someone the user tracks."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="filing_alerts")
    filing = models.ForeignKey(Filing, on_delete=models.CASCADE, related_name="alerts")
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = ["owner", "filing"]

    def __str__(self):
        return f"{self.owner}: {self.filing}"
