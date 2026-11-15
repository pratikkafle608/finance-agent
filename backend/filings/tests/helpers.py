from datetime import date

from filings.services.sec import FoundFiling, ParsedFiling

ICAHN = "0000921669"
ICAHN_ENTERPRISES = "0000813762"
ACKMAN = "0001056513"


def found(accession="0001539497-26-002987", cik=ICAHN, form="SCHEDULE 13D/A", filed_on=None):
    return FoundFiling(
        accession_no=accession,
        form=form,
        filed_on=filed_on or date.today(),
        filer_cik=cik,
        filer_name="ICAHN CARL C",
        url=f"https://www.sec.gov/Archives/edgar/data/921669/x/{accession}-index.htm",
    )


def parsed(filer_ciks=(ICAHN_ENTERPRISES, ICAHN), ticker="CTRI"):
    return ParsedFiling(
        issuer_name="Centuri Holdings, Inc.",
        issuer_cik="0001981599",
        issuer_ticker=ticker,
        filer_names=["Icahn Enterprises L.P.", "Carl C. Icahn"],
        filer_ciks=list(filer_ciks),
        facts=[
            "Icahn Enterprises L.P. / Carl C. Icahn filed a SCHEDULE 13D/A on 2026-11-13 about "
            "Centuri Holdings, Inc. (CTRI).",
            "They report beneficially owning 12,672,350 shares, 12.55% of Common Stock.",
        ],
    )
