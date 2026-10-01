import re

# Channel/card words banks put in front of the merchant ("POS 4411 ", "UPI-", "ACH DEBIT ").
_LEADING_NOISE = re.compile(
    r"^\s*(?:(?:pos|ach|upi|neft|imps|rtgs|nach|ecs|debit|credit|card|visa|mastercard|purchase|checkcard"
    r"|dbt|crd|pmt|recurring|payment|online|ecom|intl|bill|paid)\b|\d+)[\s\-/:.]*"
)
# Payment processors that prefix the real merchant: "SQ *BLUE BOTTLE", "TST* JOE'S".
_PROCESSOR_PREFIX = re.compile(r"^(?:sq|tst|pp|paypal|sp|py|in|ckm|dd|fs|sumup|zettle)\s*\*\s*")
_NOISE_WORDS = {"com", "www", "inc", "llc", "ltd", "co", "corp", "the", "us", "usa", "pos", "purchase", "payment"}


def normalize_text(description: str) -> str:
    """Lowercase, punctuation as spaces (keeping & . + ' that appear in
    merchant names like AT&T, booking.com), single-spaced."""
    return " ".join(re.sub(r"[^a-z0-9&.+']+", " ", description.lower()).split())


def merchant_key(description: str) -> str:
    """The merchant part of a bank description, so different visits to the
    same place compare equal: 'STARBUCKS #5512 SEATTLE WA' and
    'STARBUCKS #881 AUSTIN TX' -> 'starbucks', 'POS 4411 SQ *BLUE BOTTLE'
    -> 'blue bottle', 'UPI-SWIGGY-8812@ybl' -> 'swiggy'.
    """
    text = description.lower()
    while (stripped := _LEADING_NOISE.sub("", text, count=1)) != text:
        text = stripped
    text = _PROCESSOR_PREFIX.sub("", text)
    # Store numbers, references and the city/state that follow them.
    text = re.split(r"[#*\d@]", text, maxsplit=1)[0]
    words = [word for word in re.findall(r"[a-z&']+", text) if len(word) > 1 and word not in _NOISE_WORDS]
    if not words:
        words = re.findall(r"[a-z]{2,}", description.lower())[:1]
    return " ".join(words[:3])[:100]
