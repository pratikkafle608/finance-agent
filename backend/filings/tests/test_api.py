from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APITestCase

from filings import views
from filings.models import Filing, FilingAlert, TrackedFiler
from filings.services import sec

from .helpers import ICAHN


class TrackedFilerApiTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        self.client.force_authenticate(self.user)

    @mock.patch.object(views, "enqueue")
    def test_track_pads_the_cik_and_backfills(self, enqueue):
        response = self.client.post("/api/filings/tracked/", {"cik": "921669", "name": "ICAHN CARL C"}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["cik"], ICAHN)
        enqueue.assert_called_once_with(views.backfill_filer, ICAHN)

        again = self.client.post("/api/filings/tracked/", {"cik": ICAHN, "name": "Carl"}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("already track", str(again.data))

        bad = self.client.post("/api/filings/tracked/", {"cik": "icahn", "name": "x"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_list_and_delete_only_your_own(self):
        mine = TrackedFiler.objects.create(owner=self.user, cik=ICAHN, name="ICAHN CARL C")
        theirs = TrackedFiler.objects.create(
            owner=get_user_model().objects.create_user("bob"), cik=ICAHN, name="ICAHN CARL C"
        )
        self.assertEqual([t["id"] for t in self.client.get("/api/filings/tracked/").data], [mine.id])
        self.assertEqual(self.client.delete(f"/api/filings/tracked/{theirs.id}/").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/filings/tracked/{mine.id}/").status_code, 204)

    @mock.patch.object(sec, "search_entities", return_value=[{"cik": ICAHN, "name": "ICAHN CARL C"}])
    def test_search(self, search):
        self.assertEqual(self.client.get("/api/filings/tracked/search/?q=icahn").data, [{"cik": ICAHN, "name": "ICAHN CARL C"}])
        search.assert_called_once_with("icahn")
        self.assertEqual(self.client.get("/api/filings/tracked/search/?q=921669").data[0]["cik"], ICAHN)
        self.assertEqual(self.client.get("/api/filings/tracked/search/?q=a").status_code, 400)

    @override_settings(SEC_EDGAR_IDENTITY="")
    def test_search_without_identity_explains_why(self):
        response = self.client.get("/api/filings/tracked/search/?q=icahn")
        self.assertEqual(response.status_code, 503)
        self.assertIn("SEC_EDGAR_IDENTITY", response.data["error"])

    @mock.patch.object(sec, "search_entities", side_effect=RuntimeError("timeout"))
    def test_search_failure_is_a_502(self, _):
        with self.assertLogs("filings.views", "WARNING"):
            self.assertEqual(self.client.get("/api/filings/tracked/search/?q=icahn").status_code, 502)

    def test_requires_sign_in(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/filings/tracked/").status_code, 403)
        self.assertEqual(self.client.get("/api/filings/alerts/").status_code, 403)


class AlertAndFilingApiTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user("alice")
        self.other = User.objects.create_user("bob")
        self.client.force_authenticate(self.user)
        TrackedFiler.objects.create(owner=self.user, cik=ICAHN, name="ICAHN CARL C")
        self.filing = Filing.objects.create(
            accession_no="0001539497-26-002987",
            form="SCHEDULE 13D/A",
            filed_on=date(2026, 11, 13),
            filer_name="Carl C. Icahn",
            filer_ciks=f"0000813762,{ICAHN}",
            issuer_name="Centuri Holdings, Inc.",
            issuer_ticker="CTRI",
            url="https://www.sec.gov/x-index.htm",
            facts=["They report beneficially owning 12,672,350 shares, 12.55% of Common Stock."],
        )
        self.untracked = Filing.objects.create(accession_no="0000000000-26-000001", form="4", url="https://x")
        self.alert = FilingAlert.objects.create(owner=self.user, filing=self.filing)
        FilingAlert.objects.create(owner=self.other, filing=self.untracked)

    def test_alerts_unread_count_and_marking_read(self):
        alerts = self.client.get("/api/filings/alerts/").data
        self.assertEqual([a["id"] for a in alerts], [self.alert.id])
        self.assertEqual(alerts[0]["filing"]["issuer_ticker"], "CTRI")
        self.assertEqual(self.client.get("/api/filings/alerts/unread_count/").data, {"unread": 1})

        read = self.client.post(f"/api/filings/alerts/{self.alert.id}/read/").data
        self.assertIsNotNone(read["read_at"])
        self.assertEqual(self.client.get("/api/filings/alerts/?unread=1").data, [])
        self.assertEqual(self.client.get("/api/filings/alerts/unread_count/").data, {"unread": 0})

    def test_read_all_touches_only_your_alerts(self):
        self.assertEqual(self.client.post("/api/filings/alerts/read_all/").data, {"marked": 1})
        self.assertTrue(FilingAlert.objects.filter(owner=self.other, read_at__isnull=True).exists())

    def test_cannot_mark_someone_elses_alert(self):
        theirs = FilingAlert.objects.get(owner=self.other)
        self.assertEqual(self.client.post(f"/api/filings/alerts/{theirs.id}/read/").status_code, 404)

    def test_filings_lists_tracked_filers_filings(self):
        filings = self.client.get("/api/filings/filings/").data
        self.assertEqual([f["accession_no"] for f in filings], [self.filing.accession_no])
        self.assertEqual(filings[0]["facts"], self.filing.facts)
