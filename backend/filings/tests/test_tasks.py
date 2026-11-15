from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from filings import tasks
from filings.models import Filing, FilingAlert, TrackedFiler
from filings.services import record as record_module
from filings.services import sec

from .helpers import ACKMAN, ICAHN, ICAHN_ENTERPRISES, found, parsed


@mock.patch.object(sec, "parse_filing", return_value=parsed())
class PollTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.alice = User.objects.create_user("alice")
        self.bob = User.objects.create_user("bob")
        self.carol = User.objects.create_user("carol")
        TrackedFiler.objects.create(owner=self.alice, cik=ICAHN, name="ICAHN CARL C")
        TrackedFiler.objects.create(owner=self.bob, cik=ICAHN_ENTERPRISES, name="ICAHN ENTERPRISES L.P.")
        TrackedFiler.objects.create(owner=self.carol, cik=ACKMAN, name="ACKMAN WILLIAM A")

    def feed(self, by_cik):
        return mock.patch.object(sec, "live_filings", side_effect=lambda cik: by_cik.get(cik, []))

    def test_new_filing_is_parsed_and_alerts_its_trackers_once(self, parse):
        with self.feed({ICAHN: [found()]}):
            self.assertEqual(tasks.poll_tracked_filers(), 1)
            self.assertEqual(tasks.poll_tracked_filers(), 0)
        filing = Filing.objects.get()
        self.assertEqual(filing.issuer_ticker, "CTRI")
        self.assertEqual(filing.filer_name, "Icahn Enterprises L.P. / Carl C. Icahn")
        self.assertEqual(filing.cik_list, [ICAHN_ENTERPRISES, ICAHN])
        self.assertEqual(len(filing.facts), 2)
        # Alice tracks Carl Icahn; Bob tracks his co-filer; Carol neither.
        self.assertEqual(sorted(FilingAlert.objects.values_list("owner__username", flat=True)), ["alice", "bob"])
        parse.assert_called_once_with("0001539497-26-002987")

    def test_co_filers_named_in_the_filing_alert_their_trackers_once(self, _):
        # Bob tracks Icahn Enterprises, a co-filer on Carl Icahn's 13D.
        with self.feed({ICAHN: [found()]}):
            tasks.poll_tracked_filers()
        self.assertEqual(sorted(FilingAlert.objects.values_list("owner__username", flat=True)), ["alice", "bob"])
        # Seeing it again in Icahn Enterprises' own feed changes nothing.
        with self.feed({ICAHN: [found()], ICAHN_ENTERPRISES: [found(cik=ICAHN_ENTERPRISES)]}):
            tasks.poll_tracked_filers()
        self.assertEqual(Filing.objects.count(), 1)
        self.assertEqual(FilingAlert.objects.count(), 2)

    def test_co_filer_unknown_to_the_parse_is_linked_and_alerted(self, parse):
        parse.return_value = parsed(filer_ciks=[ICAHN])
        with self.feed({ICAHN: [found()], ICAHN_ENTERPRISES: [found(cik=ICAHN_ENTERPRISES)]}):
            tasks.poll_tracked_filers()
        self.assertEqual(sorted(FilingAlert.objects.values_list("owner__username", flat=True)), ["alice", "bob"])
        self.assertEqual(Filing.objects.get().cik_list, [ICAHN, ICAHN_ENTERPRISES])

    def test_filings_from_before_someone_tracked_the_filer_dont_alert_them(self, _):
        old = found(filed_on=date.today() - timedelta(days=5))
        with self.feed({ICAHN: [old]}):
            tasks.poll_tracked_filers()
        self.assertEqual(Filing.objects.count(), 1)
        self.assertFalse(FilingAlert.objects.exists())

    def test_unparseable_filing_still_alerts_and_is_retried_up_to_the_cap(self, parse):
        parse.side_effect = RuntimeError("EDGAR lagging")
        with self.feed({ICAHN: [found()]}), self.assertLogs("filings.services.record", "WARNING"):
            tasks.poll_tracked_filers()
            tasks.poll_tracked_filers()
            tasks.poll_tracked_filers()
            tasks.poll_tracked_filers()
        filing = Filing.objects.get()
        self.assertIsNone(filing.parsed_at)
        self.assertEqual(filing.parse_attempts, record_module.MAX_PARSE_ATTEMPTS)
        self.assertEqual(parse.call_count, record_module.MAX_PARSE_ATTEMPTS)
        self.assertEqual(FilingAlert.objects.count(), 1)

        parse.side_effect, parse.return_value = None, parsed()
        filing.parse_attempts = 0
        filing.save()
        with self.feed({}):
            tasks.poll_tracked_filers()
        self.assertIsNotNone(Filing.objects.get().parsed_at)

    def test_one_failing_feed_doesnt_stop_the_others(self, _):
        def live(cik):
            if cik == ACKMAN:
                raise RuntimeError("feed down")
            return [found()] if cik == ICAHN else []

        with mock.patch.object(sec, "live_filings", side_effect=live), self.assertLogs("filings.tasks", "WARNING"):
            self.assertEqual(tasks.poll_tracked_filers(), 1)

    @override_settings(SEC_EDGAR_IDENTITY="")
    def test_missing_identity_turns_alerts_off_quietly(self, _):
        with self.assertLogs("filings.tasks", "WARNING") as logs:
            self.assertEqual(tasks.poll_tracked_filers(), 0)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("SEC_EDGAR_IDENTITY", logs.output[0])


@mock.patch.object(sec, "parse_filing")
class HistoryTests(TestCase):
    def setUp(self):
        self.alice = get_user_model().objects.create_user("alice")
        TrackedFiler.objects.create(owner=self.alice, cik=ICAHN, name="ICAHN CARL C")

    def test_backfill_keeps_only_filings_by_the_filer_and_never_alerts(self, parse):
        by_icahn = [found(accession=f"0001539497-26-00{n:04d}") for n in range(7)]
        about_icahn = found(accession="0000000000-26-000001")

        def fake_parse(accession):
            return parsed(filer_ciks=["0000000001"]) if accession == about_icahn.accession_no else parsed()

        parse.side_effect = fake_parse
        with mock.patch.object(sec, "filer_history", return_value=[about_icahn] + by_icahn):
            self.assertEqual(tasks.backfill_filer(ICAHN), tasks.BACKFILL_FILINGS)
        self.assertFalse(FilingAlert.objects.exists())
        self.assertEqual(Filing.objects.filter(filer_ciks__contains=ICAHN).count(), tasks.BACKFILL_FILINGS)
        self.assertNotIn(ICAHN, Filing.objects.get(accession_no=about_icahn.accession_no).cik_list)

    def test_catch_up_alerts_for_filings_the_feed_missed(self, parse):
        parse.return_value = parsed()
        with mock.patch.object(sec, "filer_history", return_value=[found()]) as history:
            self.assertEqual(tasks.catch_up_filings(), 1)
            self.assertEqual(tasks.catch_up_filings(), 1)  # still linked, but no second alert
        self.assertEqual(history.call_args.kwargs["since"], date.today() - timedelta(days=tasks.CATCH_UP_DAYS))
        self.assertEqual(FilingAlert.objects.count(), 1)
