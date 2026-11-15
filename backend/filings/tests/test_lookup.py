from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from filings.models import Filing, FilingAlert, TrackedFiler
from filings.services import lookup, sec

from .helpers import ACKMAN, ICAHN, found, parsed


def no_edgar():
    """Fails the test if the lookup reaches EDGAR."""
    boom = mock.Mock(side_effect=AssertionError("EDGAR must not be called"))
    return mock.patch.multiple(
        sec, search_entities=boom, filer_history=boom, issuer_history=boom, parse_filing=boom, _feed=boom
    )


class LookupTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("alice")
        TrackedFiler.objects.create(owner=self.user, cik=ICAHN, name="ICAHN CARL C")
        self.icahn_filing = Filing.objects.create(
            accession_no="0001539497-26-002987",
            form="SCHEDULE 13D/A",
            filed_on=date(2026, 11, 13),
            filer_name="Icahn Enterprises L.P. / Carl C. Icahn",
            filer_ciks=f"0000813762,{ICAHN}",
            issuer_name="Centuri Holdings, Inc.",
            issuer_ticker="CTRI",
            url="https://www.sec.gov/icahn-index.htm",
            facts=["They report beneficially owning 12,672,350 shares, 12.55% of Common Stock."],
            parsed_at=timezone.now(),
        )

    def test_tracked_filer_named_in_any_question_needs_no_edgar(self):
        with no_edgar():
            self.assertEqual(lookup.filings_for_question(self.user, "Is Icahn still buying?"), [self.icahn_filing])
            self.assertEqual(lookup.filings_for_question(self.user, "How much did I spend on dining?"), [])

    def test_anonymous_users_only_see_stored_filings(self):
        with no_edgar():
            self.assertEqual(lookup.filings_for_question(None, "what did icahn file", (), True), [self.icahn_filing])
            self.assertEqual(lookup.filings_for_question(None, "insider trades at $NVDA?", ("NVDA",), True), [])

    def test_name_keys_ignore_generic_words(self):
        self.assertEqual(lookup.name_keys("Pershing Square Capital Management, L.P."), {"pershing"})
        self.assertEqual(lookup.name_keys("ICAHN CARL C"), {"icahn", "carl"})

    @mock.patch.object(sec, "parse_filing", return_value=parsed(filer_ciks=["0001234567"], ticker="NVDA"))
    @mock.patch.object(sec, "issuer_history", return_value=[found(accession="0001045810-26-000100", cik="", form="4")])
    def test_ticker_question_fetches_insider_filings_live(self, history, _):
        result = lookup.filings_for_question(self.user, "any insider selling at NVDA?", ("NVDA",), True)
        self.assertEqual([f.accession_no for f in result], ["0001045810-26-000100"])
        history.assert_called_once_with("NVDA", limit=lookup.PER_FILER)
        self.assertFalse(FilingAlert.objects.exists())
        # Linked to the insider who filed it, not to the company it's about.
        self.assertEqual(result[0].cik_list, ["0001234567"])

    @mock.patch.object(sec, "parse_filing", return_value=parsed(filer_ciks=[ACKMAN], ticker="HHH"))
    @mock.patch.object(sec, "filer_history", return_value=[found(accession="0001193125-26-000555", cik=ACKMAN)])
    @mock.patch.object(sec, "search_entities", side_effect=[[], [{"cik": ACKMAN, "name": "ACKMAN WILLIAM A"}]])
    def test_untracked_person_is_looked_up_by_name(self, search, history, _):
        result = lookup.filings_for_question(self.user, "What did Bill Ackman file this week?", (), True)
        self.assertEqual([f.accession_no for f in result], ["0001193125-26-000555"])
        self.assertEqual([c.args[0] for c in search.call_args_list], ["Bill Ackman", "Ackman"])
        history.assert_called_once_with(ACKMAN, limit=lookup.NAME_LOOKUP_CANDIDATES)

    def test_filings_question_naming_no_one_gets_the_users_latest(self):
        with no_edgar():
            result = lookup.filings_for_question(self.user, "Any new 13D filings?", (), False)
            self.assertEqual(result, [])
        with mock.patch.object(lookup, "_look_up_filer", return_value=[]):
            self.assertEqual(lookup.filings_for_question(self.user, "Any new 13D filings?", (), True), [self.icahn_filing])

    @mock.patch.object(sec, "search_entities", side_effect=RuntimeError("SEC down"))
    def test_edgar_failure_degrades_to_the_users_filings(self, _):
        TrackedFiler.objects.filter(owner=self.user).delete()
        FilingAlert.objects.create(owner=self.user, filing=self.icahn_filing)
        with self.assertLogs("filings.services.lookup", "WARNING"):
            result = lookup.filings_for_question(self.user, "What did Bill Ackman file?", (), True)
        self.assertEqual(result, [self.icahn_filing])

    def test_name_phrase_skips_question_words_and_tickers(self):
        self.assertEqual(lookup._name_phrase("What did Bill Ackman file in his latest 13D?"), "Bill Ackman")
        self.assertEqual(lookup._name_phrase("Show SEC filings for Pershing Square"), "Pershing Square")
        self.assertEqual(lookup._name_phrase("any new form 4s?"), "")

    def test_section_and_answer_quote_the_facts(self):
        section = lookup.filings_section([self.icahn_filing])
        self.assertIn("SCHEDULE 13D/A filed 2026-11-13 by Icahn Enterprises L.P. / Carl C. Icahn - Centuri Holdings", section)
        self.assertIn("- They report beneficially owning 12,672,350 shares, 12.55% of Common Stock.", section)
        self.assertIn("none found", lookup.filings_section([]))
        answer = lookup.filings_answer([self.icahn_filing])
        self.assertIn("([SEC filing](https://www.sec.gov/icahn-index.htm))", answer)

    def test_unparsed_filing_points_to_the_sec(self):
        pending = Filing.objects.create(accession_no="1", form="4", filer_name="X", url="https://sec.gov/1")
        self.assertIn("hasn't been parsed yet; details are at https://sec.gov/1", lookup.filings_section([pending]))
