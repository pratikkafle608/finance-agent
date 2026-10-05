import re
from functools import lru_cache

# Channel/card words banks put in front of the merchant ("POS 4411 ", "UPI-", "ACH DEBIT ").
_LEADING_NOISE = re.compile(
    r"^\s*(?:(?:pos|ach|upi|neft|imps|rtgs|nach|ecs|debit|credit|card|visa|mastercard|purchase|checkcard"
    r"|dbt|crd|pmt|recurring|payment|online|ecom|intl|bill|paid)\b|\d+)[\s\-/:.]*"
)
# Payment processors that prefix the real merchant: "SQ *BLUE BOTTLE", "TST* JOE'S",
# "UEP*TASTY NOODLE" - named ones, and any 2-3 letter code before a "*".
_PROCESSOR_PREFIX = re.compile(r"^(?:paypal|sumup|zettle|[a-z]{2,3})\s*\*\s*")
_NOISE_WORDS = {"com", "www", "inc", "llc", "ltd", "co", "corp", "the", "us", "usa", "pos", "purchase", "payment"}

# Card networks give the merchant's city a fixed-width field, so long names
# arrive cut short: "SALT LAKE CIT", "SULPHUR SPRIN".
CITY_FIELD_WIDTH = 13
# Towns this small still turn up on statements (Nash TX, Farmland IN).
MIN_CITY_POPULATION = 500
_CITY_ABBREVIATIONS = {"saint": "st", "st": "saint", "fort": "ft", "ft": "fort", "mount": "mt", "mt": "mount"}


def normalize_text(description: str) -> str:
    """Lowercase, punctuation as spaces (keeping & . + ' that appear in
    merchant names like AT&T, booking.com), single-spaced."""
    return " ".join(re.sub(r"[^a-z0-9&.+']+", " ", description.lower()).split())


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text)


def _city_spellings(name: str) -> set[str]:
    words = re.findall(r"[a-z]+", name.lower())
    spellings = {" ".join(words)}
    if words and words[0] in _CITY_ABBREVIATIONS:
        spellings.add(" ".join([_CITY_ABBREVIATIONS[words[0]], *words[1:]]))
    return spellings


@lru_cache(maxsize=1)
def _places() -> dict[str, tuple[set[str], set[str]]]:
    """Region code -> (city names as bare letters, cut-short city fields).
    Regions are US state codes ("TX") and, abroad, ISO alpha-3 country
    codes ("GBR"), the two ways statements end a location."""
    # Imported here: loading the gazetteer takes a couple of seconds and only
    # descriptions that end in a region code ever need it.
    import geonamescache

    cache = geonamescache.GeonamesCache(min_city_population=MIN_CITY_POPULATION)
    iso3 = {code: country["iso3"].lower() for code, country in cache.get_countries().items()}
    places: dict[str, tuple[set[str], set[str]]] = {}
    for city in cache.get_cities().values():
        region = city["admin1code"].lower() if city["countrycode"] == "US" else iso3.get(city["countrycode"])
        if not region:
            continue
        full, truncated = places.setdefault(region, (set(), set()))
        for spelling in _city_spellings(city["name"]):
            if len(spelling) > CITY_FIELD_WIDTH:
                truncated.add(spelling[:CITY_FIELD_WIDTH])
            if len(_letters(spelling)) >= 3:
                full.add(_letters(spelling))
    return places


def _cut_letters(text: str, count: int) -> str:
    """text without its last `count` non-space characters (and the spaces between them)."""
    seen = 0
    for index in range(len(text) - 1, -1, -1):
        if text[index] != " ":
            seen += 1
            if seen == count:
                return text[:index]
    return ""


def _strip_city(head: str, full: set[str], truncated: set[str]) -> tuple[str, str] | None:
    """(head without its trailing city, that city as letters), or None."""
    # Only spaces are skipped: a city run into a phone number ("TACOBELL8559731040CA")
    # isn't the city field, whatever its last letters spell.
    compact = head.replace(" ", "")
    for length in range(min(len(compact), 40), 2, -1):
        tail = compact[-length:]
        if tail.isalpha() and tail in full:
            return _cut_letters(head, length), tail
    field = head[-CITY_FIELD_WIDTH:]
    if field in truncated:
        return head[:-CITY_FIELD_WIDTH], _letters(field)
    return None


def strip_location(text: str) -> str:
    """Drops the city and state/country statements end with, spaced or run
    together: 'MERCADO LA FETexarkanaTX', 'INDIA BAZAAR PLANO Plano TX'.
    Only strips a city the gazetteer knows in that region, so a merchant
    name that merely ends in 'MO' or 'CA' is left alone."""
    text = text.lower().rstrip()
    for code_length in (2, 3):
        code = text[-code_length:]
        if not code.isalpha() or code not in _places():
            continue
        found = _strip_city(text[:-code_length].rstrip(), *_places()[code])
        if not found:
            continue
        head, city = found
        # The branch name often repeats the city: "INDIA BAZAAR PLANO PLANO TX".
        while (compact := head.replace(" ", "")).endswith(city) and len(compact) > len(city):
            head = _cut_letters(head, len(city))
        head = head.rstrip(" -,./")
        # Keep "CITY OF TEXARKANA" whole rather than reduce it to "city of".
        if re.search(r"[a-z]{2}", head) and not re.search(r"\bof$", head):
            return head
    return text


def merchant_key(description: str) -> str:
    """The merchant part of a bank description, so different visits to the
    same place compare equal: 'STARBUCKS #5512 SEATTLE WA' and
    'STARBUCKS #881 AUSTIN TX' -> 'starbucks', 'POS 4411 SQ *BLUE BOTTLE'
    -> 'blue bottle', 'UPI-SWIGGY-8812@ybl' -> 'swiggy',
    'SQ *MERCADO LA FETexarkanaTX' -> 'mercado la fe'.
    """
    text = strip_location(description)
    while (stripped := _LEADING_NOISE.sub("", text, count=1)) != text:
        text = stripped
    text = _PROCESSOR_PREFIX.sub("", text)
    # Store numbers, references and the city/state that follow them.
    text = re.split(r"[#*\d@]", text, maxsplit=1)[0]
    words = [word for word in re.findall(r"[a-z&']+", text) if len(word) > 1 and word not in _NOISE_WORDS]
    if not words:
        words = re.findall(r"[a-z]{2,}", description.lower())[:1]
    return " ".join(words[:3])[:100]
