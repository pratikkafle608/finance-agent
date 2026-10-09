"""Checks that every number in the model's answer came from what it was given.

The small model rephrases analysis well but sometimes mangles figures:
swaps two of them, invents a price target, adds a digit. Any number in the
answer must match a number in the prompt (the computed analysis, the user's
data, the question), allowing only rounding to fewer decimals.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# 1,234.56 / 31.6 / .5 / 2026; a minus sign is ignored: direction is spelled out as up/down.
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)?(\.\d+)?(?!\w|\.\w)")
# List numbering ("1. ", "2) ") is layout, not a figure. Nothing else is exempt:
# even "a beta of 2" must come from the analysis.
_LIST_MARKER = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
# Rounding to a whole number is only a fair summary of numbers this big:
# 31.6% -> 32% reads fine, a beta of 1.4 -> 1 doesn't.
WHOLE_NUMBER_ROUNDING_MIN = 10


def numbers_in(text: str) -> list[Decimal]:
    found = []
    for match in _NUMBER.finditer(text):
        whole, fraction = match.group(1) or "", match.group(2) or ""
        if not whole and not fraction:
            continue
        try:
            found.append(Decimal((whole or "0").replace(",", "") + fraction))
        except InvalidOperation:
            continue
    return found


def _decimals(number: Decimal) -> int:
    exponent = number.as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def _supported(number: Decimal, sources: set[Decimal]) -> bool:
    if number in sources:
        return True
    places = _decimals(number)
    quantum = Decimal(1).scaleb(-places)
    for source in sources:
        if _decimals(source) <= places:
            continue  # not a rounding of it: a different number
        if places == 0 and source < WHOLE_NUMBER_ROUNDING_MIN:
            continue
        if source.quantize(quantum, rounding=ROUND_HALF_UP) == number:
            return True
    return False


def unsupported_numbers(answer: str, *sources: str) -> list[str]:
    """Numbers in `answer` that don't appear in, and aren't a rounding of a
    number in, any of `sources`, in order of appearance, without duplicates."""
    allowed = {n for text in sources for n in numbers_in(text)}
    bad = [n for n in numbers_in(_LIST_MARKER.sub("", answer)) if not _supported(n, allowed)]
    return list(dict.fromkeys(str(n) for n in bad))


_UP_WORDS = r"up|rose|risen|gained|gain|grew|increased|higher|climbed|rallied|advanced"
_DOWN_WORDS = r"down|fell|fallen|dropped|drop|lost|loss|declined|decline|decreased|lower|slid|sank"
# A direction word, then at most three other words, then the percentage it applies to.
_DIRECTED_PERCENT = re.compile(
    rf"\b(?P<dir>{_UP_WORDS}|{_DOWN_WORDS})\b(?:\W+\w+){{0,3}}?\W+(?P<num>\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)


def _directions(text: str) -> dict[Decimal, set[str]]:
    found: dict[Decimal, set[str]] = {}
    for match in _DIRECTED_PERCENT.finditer(text):
        word = match.group("dir").lower()
        direction = "up" if re.fullmatch(_UP_WORDS, word) else "down"
        found.setdefault(Decimal(match.group("num")), set()).add(direction)
    return found


def contradicted_directions(answer: str, *sources: str) -> list[str]:
    """Percentages the answer moves the wrong way: the analysis said
    'down 13.8%' and the answer says it rose 13.8%. Only judged where the
    sources give that figure a single direction."""
    known: dict[Decimal, set[str]] = {}
    for text in sources:
        for number, directions in _directions(text).items():
            known.setdefault(number, set()).update(directions)
    bad = []
    for number, directions in _directions(answer).items():
        expected = known.get(number)
        if expected and len(expected) == 1 and directions - expected:
            bad.append(f"{number}%")
    return bad


# Phrases that contradict each verdict from analysis_flags. Matching is
# deliberately blunt: a false alarm only means the exact analysis is shown
# instead of the reworded one.
_MARKET = r"(?:the )?(?:market|s&p(?: 500)?)"
# Trend "up" means above both averages, "down" below both.
_AVERAGE = r"(?:its |the |both )?(?:(?:50|200)-day|moving)"
_CONTRADICTIONS = {
    ("more_volatile", True): (
        rf"less volatile|lower volatility|less risky than {_MARKET}|safer than {_MARKET}|more stable than {_MARKET}"
        r"|not (?:considered |very |particularly )?risky|low[- ]risk|low volatility"
    ),
    ("more_volatile", False): rf"more volatile|higher volatility|riskier than {_MARKET}|more risky than {_MARKET}",
    ("trend", "up"): rf"downtrend|downward trend|down-trend|sideways|bearish trend|trending (?:down|lower)|below {_AVERAGE}",
    ("trend", "down"): rf"uptrend|upward trend|up-trend|sideways|bullish trend|trending (?:up|higher)|above {_AVERAGE}",
    ("beta", "low"): r"(?:above-average|high|higher|elevated) beta|beta (?:is )?(?:above|over|greater than) 1",
    ("beta", "high"): r"(?:below-average|low|lower) beta|beta (?:is )?(?:below|under|less than) 1",
    ("cross", "golden"): r"death cross",
    ("cross", "death"): r"golden cross",
    ("rsi", "neutral"): r"overbought|oversold",
    ("rsi", "overbought"): r"oversold",
    ("rsi", "oversold"): r"overbought",
    ("macd", "up"): r"momentum (?:is )?(?:fading|weakening|slowing|declining)|losing momentum",
    ("macd", "down"): r"momentum (?:is )?(?:building|strengthening|rising|growing|increasing)|gaining momentum",
}


def contradicted_readings(answer: str, flags: dict) -> list[str]:
    """Phrases in the answer that say the opposite of the analysis's
    verdicts: "less volatile than the market" for a stock that was more."""
    found = []
    for (key, value), pattern in _CONTRADICTIONS.items():
        if flags.get(key) == value:
            match = re.search(rf"\b(?:{pattern})\b", answer, re.IGNORECASE)
            if match:
                found.append(match.group(0))
    return found


# Which metric each analysis sentence (market.services.analysis.describe_analysis)
# is about, and words an answer must use near that metric's numbers.
_FACT_TOPICS = [
    (r"Last close", r"clos|price|trad|shares?"),
    (r"Return over", r"return|gain|rose|risen|up|grew|climb|perform|year"),
    (r"The S&P 500", r"s&p|market|spy|index|benchmark"),
    (r"Volatility", r"volatil|swing|fluctuat"),
    (r"Worst drop", r"drop|drawdown|declin|fell|fall|low|peak|loss"),
    (r"Sharpe", r"sharpe|risk-adjusted|treasury|t-bill|risk-free"),
    (r"Beta", r"beta"),
    (r"Price is", r"average|sma|moving"),
    (r"Momentum \(RSI\)", r"rsi|relative strength|momentum"),
]
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")
# "Oct 6, 2025" / "2025-10-06" / "2026": a date's parts aren't a figure of any one measure.
_DATE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?\b"
    r"|\b\d{4}-\d{2}-\d{2}\b|\b(?:19|20)\d{2}\b",
    re.IGNORECASE,
)


def _number_topics(facts: list[str]) -> dict[Decimal, set[int]]:
    topics: dict[Decimal, set[int]] = {}
    for fact in facts:
        for index, (start, _) in enumerate(_FACT_TOPICS):
            if re.match(start, fact):
                for number in numbers_in(_DATE.sub(" ", fact)):
                    topics.setdefault(number, set()).add(index)
                break
    return topics


def misattributed_numbers(answer: str, facts: list[str]) -> list[str]:
    """Analysis figures quoted next to the wrong metric: the 24.6% volatility
    presented as the return. A figure that belongs to one metric must share
    its sentence with a word naming that metric; figures several metrics
    share (dates, mostly) aren't judged."""
    topics = _number_topics(facts)
    bad = []
    for sentence in _SENTENCE_END.split(answer):
        for number in numbers_in(_DATE.sub(" ", sentence)):
            owners = set()
            for source, indexes in topics.items():
                if _supported(number, {source}):
                    owners |= indexes
            if len(owners) != 1:
                continue
            keywords = _FACT_TOPICS[owners.pop()][1]
            if not re.search(keywords, sentence, re.IGNORECASE):
                bad.append(str(number))
    return list(dict.fromkeys(bad))
