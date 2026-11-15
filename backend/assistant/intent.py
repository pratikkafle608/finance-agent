import re

FINANCIAL_ADVICE = "financial_advice"
MARKET = "market"
BUDGET_STATUS = "budget_status"
ACCOUNT_BALANCE = "account_balance"
SPENDING_SUMMARY = "spending_summary"
TRANSACTION_SEARCH = "transaction_search"
ADD_TRANSACTION = "add_transaction"
UPDATE_TRANSACTION = "update_transaction"
SEC_FILINGS = "sec_filings"
GENERAL = "general"

# Commands that change data rather than ask about it; checked before the
# question patterns ("add $500 for rent" mustn't read as savings advice).
# Questions ("can you rent in personal finance?") never change data.
_QUESTION = re.compile(r"\?|^\s*(can|could|would|will|how|what|why|when|where|which|who|is|are|do|does|did)", re.IGNORECASE)
_ADD_COMMAND = re.compile(r"\b(add|log|record|track|enter|create|i paid|i bought)\b", re.IGNORECASE)
_NOT_A_TRANSACTION = re.compile(r"\b(goals?|budgets?|watchlist|stocks?|shares?|portfolio|etf)\b", re.IGNORECASE)
_UPDATE_COMMAND = re.compile(r"\b(update|change|edit|set|correct|fix|modify|cancel|stop|end|pause|make)\b", re.IGNORECASE)
_UPDATE_TARGET = re.compile(
    r"\b(transactions?|subscriptions?|payments?|bills?|charges?|expenses?|recurring|fixed|variable)\b|\bto\s+\$?\d",
    re.IGNORECASE,
)

# Order matters: more specific intents are checked first. Filings questions
# come first: "should I buy what Icahn filed for?" is about the filing. Advice questions
# ("can I afford to invest $500 in AAPL?") need both the user's finances
# and market data, so they win over the narrower intents.
_PATTERNS = [
    # Questions about what a person or fund filed with the SEC: Form 4
    # insider trades and Schedule 13D stakes ("what did Icahn file?").
    (
        SEC_FILINGS,
        re.compile(
            r"\bform\s*4s?\b|\b(schedule\s*)?13\s*-?d(/a)?s?\b|\binsiders?\b|\bsec\b|\bedgar\b|"
            # "tax filing" and "filed a dispute" aren't SEC filings.
            r"(?<!\btax )(?<!\btaxes )\bfil(ed|ing|ings)\b(?!\s+(a\s+)?(tax|taxes|return|claim|dispute|complaint))|"
            r"\bdid\b.*\bfile\b|\bbillionaires?\b|\bhedge funds?\b|\b10% owner",
            re.IGNORECASE,
        ),
    ),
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
    if not _NOT_A_TRANSACTION.search(message) and not _QUESTION.search(message):
        if _ADD_COMMAND.search(message) and re.search(r"\d", message):
            return ADD_TRANSACTION
        if _UPDATE_COMMAND.search(message) and _UPDATE_TARGET.search(message):
            return UPDATE_TRANSACTION
    for intent, pattern in _PATTERNS:
        if pattern.search(message):
            return intent
    # "How is $NVDA doing?" names a ticker without any market keyword.
    return MARKET if tickers else GENERAL
