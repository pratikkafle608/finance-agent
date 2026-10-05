import re

FINANCIAL_ADVICE = "financial_advice"
MARKET = "market"
BUDGET_STATUS = "budget_status"
ACCOUNT_BALANCE = "account_balance"
SPENDING_SUMMARY = "spending_summary"
TRANSACTION_SEARCH = "transaction_search"
GENERAL = "general"

# Order matters: more specific intents are checked first. Advice questions
# ("can I afford to invest $500 in AAPL?") need both the user's finances
# and market data, so they win over the narrower intents.
_PATTERNS = [
    (
        FINANCIAL_ADVICE,
        re.compile(
            r"\bshould i\b|\bcan i afford\b|\bafford\b|\badvice\b|\badvise\b|\brecommend|"
            r"\binvest(ing|ment)?\b|\bsav(e|ing)\b|\bretire(ment)?\b|\bemergency fund\b|"
            r"\bdebt\b|\bportfolio\b|\bgoals?\b|\bfinancial (plan|situation|health)\b",
            re.IGNORECASE,
        ),
    ),
    (BUDGET_STATUS, re.compile(r"\bbudgets?\b|over[- ]budget|under[- ]budget", re.IGNORECASE)),
    (
        MARKET,
        re.compile(
            r"\bstocks?\b|\bshares?\b|\bmarkets?\b|\bticker\b|\bnews\b|\betfs?\b|\bcrypto\w*\b|"
            r"\bwatchlist\b|\bearnings\b|\bnasdaq\b|\bs&p\b|\bdow\b|\btrading\b",
            re.IGNORECASE,
        ),
    ),
    (ACCOUNT_BALANCE, re.compile(r"\bbalance(s)?\b|how much.*\b(have|left)\b", re.IGNORECASE)),
    (SPENDING_SUMMARY, re.compile(r"\bspen(d|t|ding)\b|\bexpenses?\b", re.IGNORECASE)),
    (TRANSACTION_SEARCH, re.compile(r"\btransactions?\b|\bcharges?\b|\bpayments?\b|\bpurchases?\b", re.IGNORECASE)),
]

# "$aapl" / "$BRK-B" is always treated as a ticker.
_CASHTAG = re.compile(r"\$([A-Za-z][A-Za-z0-9]{0,4}(?:[.-][A-Za-z]{1,3})?)\b")
# Bare uppercase words ("AAPL", "BTC-USD") count only if already a known Symbol,
# so ordinary capitalised words like "I" or "IRA" aren't mistaken for tickers.
_BARE_TICKER = re.compile(r"\b[A-Z][A-Z0-9]{0,4}(?:[.-][A-Z]{1,3})?\b")

MAX_TICKERS = 5


def extract_tickers(message: str, known_tickers=frozenset()) -> list[str]:
    found = [match.upper() for match in _CASHTAG.findall(message)]
    found += [word for word in _BARE_TICKER.findall(message) if word in known_tickers]
    return list(dict.fromkeys(found))[:MAX_TICKERS]


def classify_intent(message: str, tickers=()) -> str:
    for intent, pattern in _PATTERNS:
        if pattern.search(message):
            return intent
    # "How is $NVDA doing?" names a ticker without any market keyword.
    return MARKET if tickers else GENERAL
