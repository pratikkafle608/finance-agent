from datetime import date
from types import SimpleNamespace as NS
from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from filings.services import sec

from .helpers import ICAHN


def feed_entry(title, form="SCHEDULE 13D/A", accession="0001539497-26-002987"):
    return {
        "form_type": form,
        "raw_title": title,
        "company_name": "ICAHN CARL C",
        "filing_url": f"https://www.sec.gov/Archives/edgar/data/921669/000153949726002987/{accession}-index.htm",
        "raw_summary": f"<b>Filed:</b> 2026-11-13 <b>AccNo:</b> {accession} <b>Size:</b> 18 KB",
    }


class FeedEntryTests(SimpleTestCase):
    def test_filing_made_by_the_cik_is_kept(self):
        item = sec.parse_feed_entry(feed_entry("SCHEDULE 13D/A - ICAHN CARL C (0000921669) (Filed by)"), ICAHN)
        self.assertEqual(item.accession_no, "0001539497-26-002987")
        self.assertEqual(item.form, "SCHEDULE 13D/A")
        self.assertEqual(item.filed_on, date(2026, 11, 13))
        self.assertEqual(item.filer_cik, ICAHN)
        self.assertEqual(item.filer_name, "ICAHN CARL C")

    def test_form_4_reporting_owner_is_kept(self):
        entry = feed_entry("4 - ICAHN CARL C (0000921669) (Reporting)", form="4")
        self.assertIsNotNone(sec.parse_feed_entry(entry, ICAHN))

    def test_filings_about_the_cik_or_other_forms_are_skipped(self):
        about = feed_entry("SCHEDULE 13D/A - BERKSHIRE HATHAWAY INC (0001067983) (Subject)")
        self.assertIsNone(sec.parse_feed_entry(about, "0001067983"))
        prospectus = feed_entry("FWP - ICAHN CARL C (0000921669) (Filed by)", form="FWP")
        self.assertIsNone(sec.parse_feed_entry(prospectus, ICAHN))
        someone_else = feed_entry("4 - DOE JANE (0000000001) (Reporting)", form="4")
        self.assertIsNone(sec.parse_feed_entry(someone_else, ICAHN))

    def test_accession_falls_back_to_the_summary(self):
        entry = feed_entry("4 - ICAHN CARL C (0000921669) (Reporting)", form="4")
        entry["filing_url"] = "https://www.sec.gov/somewhere"
        self.assertEqual(sec.parse_feed_entry(entry, ICAHN).accession_no, "0001539497-26-002987")

    def test_live_filings_dedupes_and_filters(self):
        feed = mock.Mock()
        feed.fetch_recent_filings.return_value = [
            feed_entry("SCHEDULE 13D/A - ICAHN CARL C (0000921669) (Filed by)"),
            feed_entry("SCHEDULE 13D/A - ICAHN CARL C (0000921669) (Filed by)"),
            feed_entry("SCHEDULE 13D/A - CENTURI (0001981599) (Subject)"),
        ]
        with mock.patch.object(sec, "_feed", return_value=feed):
            self.assertEqual(len(sec.live_filings(ICAHN)), 1)
        feed.fetch_recent_filings.assert_called_once_with(count=sec.FEED_COUNT, cik=ICAHN)


class IdentityTests(SimpleTestCase):
    @override_settings(SEC_EDGAR_IDENTITY=" ")
    def test_blank_identity_refuses_to_run(self):
        with self.assertRaises(sec.SecNotConfigured):
            sec.identity()

    @override_settings(SEC_EDGAR_IDENTITY="Selfonomics ops@example.com")
    def test_search_sends_the_identity(self):
        def handler(request):
            self.assertEqual(request.headers["User-Agent"], "Selfonomics ops@example.com")
            self.assertEqual(request.url.params["keysTyped"], "icahn")
            hits = [{"_id": "921669", "_source": {"entity": "ICAHN CARL C"}}]
            return httpx.Response(200, json={"hits": {"hits": hits}})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with mock.patch.object(sec.httpx, "get", side_effect=lambda url, **kw: client.get(url, **kw)):
            self.assertEqual(sec.search_entities("icahn"), [{"cik": ICAHN, "name": "ICAHN CARL C"}])

    def test_pad_cik(self):
        self.assertEqual(sec.pad_cik(921669), ICAHN)
        self.assertEqual(sec.pad_cik("CIK 921669"), ICAHN)
        with self.assertRaises(ValueError):
            sec.pad_cik("icahn")


def trade(kind, shares, price, value, security="Common Stock, $0.01 par value per share", derivative=False):
    return NS(
        code_description=kind,
        display_name=kind,
        transaction_type=kind.lower(),
        security_title=security,
        security_type="derivative" if derivative else "non-derivative",
        is_derivative=derivative,
        shares=shares,
        price_per_share=price,
        value=value,
    )


def form4(transactions, net=-1000433, net_value=-20000000.0, remaining=12835611, plan=False):
    summary = NS(
        insider_name="ICAHN CARL C",
        position="10% Owner",
        reporting_date="2026-11-09",
        transactions=transactions,
        net_change=net,
        net_value=net_value,
        remaining_shares=remaining,
        has_10b5_1_plan=plan,
    )
    return NS(
        get_ownership_summary=lambda: summary,
        issuer=NS(cik="0001981599", name="Centuri Holdings, Inc.", ticker="ctri"),
        reporting_owners=NS(owners=[NS(cik="0000921669", name="ICAHN CARL C"), NS(cik="1313666", name="ICAHN PARTNERS LP")]),
    )


class Form4FactsTests(SimpleTestCase):
    def test_open_market_sales(self):
        doc = form4([trade("Open Market Sale", 625570, 21.0, 13136970.0), trade("Open Market Sale", 374430, 21.0, 7863030.0)])
        result = sec.form4_facts(doc, "4", date(2026, 11, 12))
        self.assertEqual(result.issuer_ticker, "CTRI")
        self.assertEqual(result.filer_ciks, [ICAHN, "0001313666"])
        self.assertEqual(
            result.facts,
            [
                "ICAHN CARL C / ICAHN PARTNERS LP (10% Owner) filed a Form 4 on 2026-11-12 about "
                "Centuri Holdings, Inc. (CTRI), for trades dated 2026-11-09.",
                "Open Market Sale: 625,570 shares of Common Stock at $21.00 per share ($13,136,970 in total).",
                "Open Market Sale: 374,430 shares of Common Stock at $21.00 per share ($7,863,030 in total).",
                "Net: sold 1,000,433 shares worth $20,000,000.",
                "Shares held after these trades: 12,835,611.",
            ],
        )

    def test_derivatives_are_labelled_and_long_lists_cut(self):
        warrant = trade("Grant", 133216, 10.0, None, security="Warrant to Purchase Common Stock", derivative=True)
        doc = form4([warrant] + [trade("Open Market Purchase", 1, 5.5, 5.5)] * 7, net=133216, net_value=732688.0, plan=True)
        facts = sec.form4_facts(doc, "4", None).facts
        self.assertEqual(facts[1], "Derivative grant: 133,216 of Warrant to Purchase Common Stock.")
        self.assertIn("Open Market Purchase: 1 shares of Common Stock at $5.50 per share ($5.50 in total).", facts)
        self.assertIn("Plus 2 more transactions in the filing.", facts)
        self.assertIn("Net: bought 133,216 shares worth $732,688.", facts)
        self.assertEqual(facts[-1], "The trades were made under a pre-arranged Rule 10b5-1 trading plan.")


def person(name, cik, shares, percent):
    return NS(name=name, cik=cik, aggregate_amount=shares, percent_of_class=percent)


class Schedule13DFactsTests(SimpleTestCase):
    def doc(self, purpose=None, persons=None):
        return NS(
            issuer_info=NS(cik="0001981599", name="Centuri Holdings, Inc."),
            reporting_persons=persons
            or [person("Icahn Enterprises L.P.", "0000813762", 12672350, 12.55), person("Carl C. Icahn", ICAHN, 12672350, 12.55)],
            is_amendment=True,
            amendment_number=7,
            date_of_event="11/11/2026",
            total_percent=12.55,
            total_shares=12672350,
            security_info=NS(title="Common Stock, par value $0.01 per share"),
            items=NS(item4_purpose_of_transaction=purpose),
        )

    @mock.patch("edgar.reference.tickers.find_ticker", return_value="ctri")
    def test_ownership_facts(self, _):
        result = sec.schedule13d_facts(self.doc(), "SCHEDULE 13D/A", date(2026, 11, 13))
        self.assertEqual(result.issuer_ticker, "CTRI")
        self.assertEqual(result.filer_ciks, ["0000813762", ICAHN])
        self.assertEqual(
            result.facts,
            [
                "Icahn Enterprises L.P. / Carl C. Icahn filed a SCHEDULE 13D/A (amendment no. 7) on 2026-11-13 "
                "about Centuri Holdings, Inc. (CTRI).",
                "Date of the event that required the filing: 11/11/2026.",
                "They report beneficially owning 12,672,350 shares, 12.55% of Common Stock.",
                "Icahn Enterprises L.P.: 12,672,350 shares (12.55%).",
                "Carl C. Icahn: 12,672,350 shares (12.55%).",
            ],
        )

    @mock.patch("edgar.reference.tickers.find_ticker", side_effect=KeyError("no ticker"))
    def test_purpose_is_excerpted_and_missing_ticker_tolerated(self, _):
        purpose = "The Reporting Persons acquired the shares for investment.\n\n" + "word " * 200
        result = sec.schedule13d_facts(self.doc(purpose, [person("Pershing Square", "1336528", 100, 5.1)]), "SCHEDULE 13D", None)
        self.assertEqual(result.issuer_ticker, "")
        self.assertTrue(result.facts[0].startswith("Pershing Square filed a SCHEDULE 13D (amendment no. 7) about"))
        last = result.facts[-1]
        self.assertTrue(last.startswith("Purpose of the transaction (Item 4, excerpt): The Reporting Persons acquired"))
        self.assertTrue(last.endswith("…"))
        self.assertLess(len(last), sec.PURPOSE_CHARS + 60)
        # One reporting person: no per-person breakdown.
        self.assertFalse(any(f.startswith("Pershing Square:") for f in result.facts))


class FeedImportTests(SimpleTestCase):
    @override_settings(SEC_EDGAR_IDENTITY="Selfonomics ops@example.com")
    def test_importing_py_sec_edgar_leaves_the_root_logger_alone(self):
        """py-sec-edgar clears the root handlers when imported (which
        silenced the Celery worker); _feed() must put them back."""
        import logging
        import sys

        cached = {name: mod for name, mod in sys.modules.items() if name.startswith("py_sec_edgar")}
        for name in cached:
            del sys.modules[name]  # so the import runs again, side effects and all
        root = logging.getLogger()
        sentinel = logging.NullHandler()
        root.addHandler(sentinel)
        before, level = list(root.handlers), root.level
        try:
            feed = sec._feed()
            self.assertEqual(root.handlers, before)
            self.assertEqual(root.level, level)
            self.assertEqual(type(feed).__name__, "RecentFilingsFeed")
            from py_sec_edgar.settings import settings as pse_settings

            self.assertEqual(pse_settings.user_agent, "Selfonomics ops@example.com")
        finally:
            root.removeHandler(sentinel)
            sys.modules.update(cached)
