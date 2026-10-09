from django.test import SimpleTestCase

from assistant.factcheck import (
    contradicted_directions,
    contradicted_readings,
    misattributed_numbers,
    numbers_in,
    unsupported_numbers,
)

ANALYSIS = (
    "- Last close: 336.67 USD on Oct 7, 2026.\n"
    "- Return over the past year (Oct 6, 2025 to Oct 7, 2026): up 31.6%.\n"
    "- Worst drop: down 13.8% from its peak on Dec 2, 2025 to its low on Jan 20, 2026.\n"
    "- Sharpe ratio: 1.12. Beta vs the S&P 500: 0.68. Account balance 1,300.69 USD."
)


class NumbersTests(SimpleTestCase):
    def test_reads_decimals_thousands_and_ignores_words_with_digits(self):
        self.assertEqual([str(n) for n in numbers_in("1,300.69 and 31.6% vs .5, deepseek-r1 1.5B, 2026.")],
                         ["1300.69", "31.6", "0.5", "2026"])


class UnsupportedNumbersTests(SimpleTestCase):
    def check(self, answer):
        return unsupported_numbers(answer, ANALYSIS)

    def test_exact_figures_pass(self):
        self.assertEqual(self.check("AAPL closed at 336.67 USD, up 31.6%, with a Sharpe of 1.12."), [])

    def test_sensible_rounding_passes(self):
        self.assertEqual(self.check("Up about 32% this year; beta of 0.7; balance $1,300.7."), [])

    def test_invented_or_altered_figures_fail(self):
        self.assertEqual(self.check("A price target of 400 and a 13.2% worst drop."), ["400", "13.2"])

    def test_small_figures_cant_be_rounded_or_invented(self):
        # A beta of 0.68 is not "a beta of 1", and no number is exempt for being small.
        self.assertEqual(self.check("Beta of 1."), ["1"])
        self.assertEqual(self.check("Beta of 4."), ["4"])

    def test_list_numbering_is_not_a_figure(self):
        self.assertEqual(self.check("1. Up 31.6%.\n2) Sharpe 1.12."), [])

    def test_dates_from_the_analysis_pass(self):
        self.assertEqual(self.check("Its worst drop ran from Dec 2, 2025 to Jan 20, 2026."), [])


class DirectionTests(SimpleTestCase):
    def test_same_direction_passes(self):
        self.assertEqual(contradicted_directions("It rose 31.6% and fell 13.8% at its worst.", ANALYSIS), [])

    def test_flipped_direction_fails(self):
        self.assertEqual(contradicted_directions("It gained 13.8% from its peak.", ANALYSIS), ["13.8%"])

    def test_rounded_figures_without_a_known_direction_are_left_to_the_number_check(self):
        self.assertEqual(contradicted_directions("It dropped 32%.", ANALYSIS), [])


class ReadingTests(SimpleTestCase):
    FLAGS = {"more_volatile": True, "trend": "up", "cross": "golden", "rsi": "neutral", "macd": "down", "beta": "low"}

    def test_consistent_readings_pass(self):
        answer = "It is more volatile than the S&P 500, in an uptrend with a golden cross; momentum is fading."
        self.assertEqual(contradicted_readings(answer, self.FLAGS), [])

    def test_each_contradiction_is_named(self):
        answer = "Less volatile than the market, trading sideways, a death cross, overbought, and gaining momentum."
        self.assertEqual(
            contradicted_readings(answer, self.FLAGS),
            ["Less volatile", "sideways", "death cross", "overbought", "gaining momentum"],
        )

    def test_misplaced_moving_average_is_caught(self):
        answer = "The price is above its 50-day average but below its 200-day average."
        self.assertEqual(contradicted_readings(answer, self.FLAGS), ["below its 200-day"])

    def test_risk_and_beta_misreadings_are_caught(self):
        answer = "It is not considered risky, with an above-average beta."
        self.assertEqual(contradicted_readings(answer, self.FLAGS), ["not considered risky", "above-average beta"])

    def test_unknown_verdicts_check_nothing(self):
        self.assertEqual(contradicted_readings("Overbought and sideways.", {}), [])


class AttributionTests(SimpleTestCase):
    FACTS = [
        "Return over the past year (Oct 6, 2025 to Oct 7, 2026): up 31.6%.",
        "The S&P 500 (SPY) over the same dates: up 17.0%.",
        "Volatility over the past year: 24.6% annualized (how much the price swings); it is more volatile "
        "than the S&P 500, whose volatility was 13.0%.",
        "Beta vs the S&P 500: 0.68, meaning that when the market moved, this stock on average moved 0.68 times as much.",
    ]

    def test_figures_beside_their_measure_pass(self):
        answer = "Apple returned about 32% vs the S&P 500's 17.0%. Volatility was 24.6%; beta 0.68."
        self.assertEqual(misattributed_numbers(answer, self.FACTS), [])

    def test_volatility_quoted_as_performance_fails(self):
        answer = "Apple is outperforming the S&P 500 by 24.6% versus 13.0%."
        self.assertEqual(misattributed_numbers(answer, self.FACTS), ["24.6", "13.0"])

    def test_shared_figures_like_dates_are_not_judged(self):
        self.assertEqual(misattributed_numbers("Since Oct 6, 2025.", self.FACTS), [])
