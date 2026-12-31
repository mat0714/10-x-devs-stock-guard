import random
import time
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from detection.patterns import score_head_shoulders
from detection.pivots import atr, find_pivots
from detection.services import (
    ATR_PERIOD,
    MIN_PIVOT_SEPARATION,
    PIVOT_DEVIATION,
    SHOULDER_TOLERANCE,
    FormationEvidence,
    FormationScore,
    PivotRef,
    score_formation,
)
from marketdata.providers import Candle
from marketdata.services import PriceSeries, PriceUnavailable


def _candles(rows, *, start=date(2024, 1, 1)):
    return [
        Candle(
            date=start + timedelta(days=offset),
            open=Decimal(str(close)),
            high=Decimal(str(high)),
            low=Decimal(str(low)),
            close=Decimal(str(close)),
            volume=None,
        )
        for offset, (high, low, close) in enumerate(rows)
    ]


class PivotTests(TestCase):
    def test_atrReturnsNoneWhenSeriesHasPeriodOrFewerBars(self):
        candles = _candles([(10, 8, 9)] * 5)

        self.assertIsNone(atr(candles, 5))
        self.assertIsNone(atr(candles, 6))

    def test_atrReturnsNoneWhenPeriodIsNotPositive(self):
        candles = _candles([(10, 8, 9)] * 5)

        self.assertIsNone(atr(candles, 0))
        self.assertIsNone(atr(candles, -1))

    def test_atrReturnsPositiveFloatWhenSeriesHasEnoughBars(self):
        candles = _candles([(10, 8, 9)] * 6)

        result = atr(candles, 4)

        self.assertIsInstance(result, float)
        self.assertGreater(result, 0.0)
        self.assertAlmostEqual(result, 2.0)

    def test_findPivotsReturnsConfirmedHighThenConfirmedLowWhenSeriesRisesFallsAndRises(self):
        candles = _candles(
            [
                (10, 9, 9.5),
                (11, 10, 10.5),
                (12, 11, 11.5),
                (12, 10, 10.5),
                (11, 9, 9.5),
                (11, 9, 9.5),
                (12, 10, 11.5),
            ]
        )

        pivots = find_pivots(candles, atr_value=1.0, deviation=1.0)

        confirmed = [pivot for pivot in pivots if pivot.confirmed]
        self.assertEqual([pivot.kind for pivot in confirmed], ["high", "low"])
        self.assertEqual([pivot.price for pivot in confirmed], [12.0, 9.0])
        self.assertEqual([pivot.index for pivot in confirmed], [2, 4])
        self.assertEqual(
            [pivot.date for pivot in confirmed],
            [candles[2].date, candles[4].date],
        )
        self.assertEqual(
            [pivot.index for pivot in pivots],
            sorted(pivot.index for pivot in pivots),
        )

    def test_findPivotsReturnsSingleUnconfirmedHighWhenSeriesOnlyRises(self):
        candles = _candles(
            [
                (10, 9, 9.5),
                (11, 10, 10.5),
                (12, 11, 11.5),
            ]
        )

        pivots = find_pivots(candles, atr_value=1.0, deviation=1.0)

        self.assertEqual(len(pivots), 1)
        pivot = pivots[0]
        self.assertEqual(pivot.kind, "high")
        self.assertEqual(pivot.price, 12.0)
        self.assertEqual(pivot.index, 2)
        self.assertFalse(pivot.confirmed)

    def test_findPivotsDoesNotConfirmPivotWhenRetraceIsSmallerThanThreshold(self):
        candles = _candles(
            [
                (10, 9, 9.5),
                (12, 11, 11.5),
                (12.5, 11.5, 12.0),
            ]
        )

        pivots = find_pivots(candles, atr_value=10.0, deviation=1.0)

        self.assertEqual([pivot for pivot in pivots if pivot.confirmed], [])
        self.assertEqual(len(pivots), 1)
        self.assertEqual(pivots[0].kind, "high")
        self.assertFalse(pivots[0].confirmed)

    def test_findPivotsReturnsEmptyListWhenInputIsEmpty(self):
        self.assertEqual(find_pivots([], atr_value=1.0, deviation=1.0), [])


def _series(
    legs,
    *,
    start=104.0,
    spread=0.5,
    start_date=date(2024, 1, 1),
):
    closes = []
    price = start
    for bars, step in legs:
        for _ in range(bars):
            price += step
            closes.append(price)
    candles = []
    previous = start
    for offset, close in enumerate(closes):
        candles.append(
            Candle(
                date=start_date + timedelta(days=offset),
                open=Decimal(str(round(previous, 4))),
                high=Decimal(str(round(close + spread, 4))),
                low=Decimal(str(round(close - spread, 4))),
                close=Decimal(str(round(close, 4))),
                volume=None,
            )
        )
        previous = close
    return tuple(candles)


def _price_series(candles, *, status="ok"):
    return PriceSeries(symbol="AAPL", candles=candles, status=status)


FORMING_DOUBLE_TOP_LEGS = (
    (10, -0.4),
    (20, 1.0),
    (20, -0.6),
    (20, 0.6),
    (5, 0.0),
)

CONFIRMED_DOUBLE_TOP_LEGS = (
    (10, -0.4),
    (20, 1.0),
    (20, -0.6),
    (20, 0.6),
    (12, -1.2),
)

HEAD_SHOULDERS_LEGS = (
    (20, 1.0),
    (15, -0.8),
    (20, 1.2),
    (16, -1.25),
    (9, 1.0),
    (4, -0.1),
)

REJECTED_SECOND_PEAK_LEGS = (
    (10, -0.4),
    (20, 1.0),
    (20, -0.6),
    (20, 1.05),
    (5, -0.2),
)

NOISY_RAMP_LEG = (40, 1.5)
NOISY_PREFIX_BARS = 449 - NOISY_RAMP_LEG[0]
NOISY_PREFIX_SIGMA = 4.0
NOISY_SERIES_SEED = 19
PLANTED_HEAD_SHOULDERS_LEGS = (
    (8, 1.1),
    (10, -1.4),
    (12, 1.6),
    (10, -1.5),
    (10, 1.1),
)
PLANTED_HEAD_SHOULDERS_INDEXES = (457, 467, 479, 489, 499)
# The ramp lifts the planted pattern above the noisy prefix so it is a genuine
# top of the prevailing range rather than a bounce inside a downtrend.
NOISY_PLANTED_LEGS = (NOISY_RAMP_LEG, *PLANTED_HEAD_SHOULDERS_LEGS)


def _noisy_candles(
    *,
    seed=NOISY_SERIES_SEED,
    prefix_bars=NOISY_PREFIX_BARS,
    sigma=NOISY_PREFIX_SIGMA,
    planted_legs=NOISY_PLANTED_LEGS,
    spread=0.5,
    start=100.0,
    start_date=date(2024, 1, 1),
):
    rng = random.Random(seed)
    closes = [start]
    for _ in range(prefix_bars):
        closes.append(closes[-1] + rng.gauss(0.0, sigma))
    price = closes[-1]
    for bars, step in planted_legs:
        for _ in range(bars):
            price += step
            closes.append(price)
    candles = []
    previous = start
    for offset, close in enumerate(closes):
        candles.append(
            Candle(
                date=start_date + timedelta(days=offset),
                open=Decimal(str(round(previous, 4))),
                high=Decimal(str(round(close + spread, 4))),
                low=Decimal(str(round(close - spread, 4))),
                close=Decimal(str(round(close, 4))),
                volume=None,
            )
        )
        previous = close
    return tuple(candles)


class ScoreFormationTests(TestCase):
    def test_scoreFormationReturnsFormingDoubleTopWhenSecondPeakStallsAtFirstPeak(self):
        result = score_formation(_price_series(_series(FORMING_DOUBLE_TOP_LEGS)))

        self.assertEqual(result.pattern, "double_top")
        self.assertEqual(result.stage, "forming")
        self.assertIn(result.grade, ("medium", "high"))
        self.assertGreaterEqual(result.score, 0.45)
        self.assertIsNotNone(result.evidence)

    def test_scoreFormationReturnsConfirmedDoubleTopWhenPriceBreaksTheTrough(self):
        result = score_formation(_price_series(_series(CONFIRMED_DOUBLE_TOP_LEGS)))

        self.assertEqual(result.pattern, "double_top")
        self.assertEqual(result.stage, "confirmed")
        self.assertEqual(result.grade, "high")
        self.assertIsNotNone(result.evidence)

    def test_scoreFormationReturnsFormingHeadShouldersWhenRightShoulderMatchesLeft(self):
        result = score_formation(_price_series(_series(HEAD_SHOULDERS_LEGS)))

        self.assertEqual(result.pattern, "head_shoulders")
        self.assertEqual(result.stage, "forming")
        self.assertIn(result.grade, ("medium", "high"))
        self.assertIsNotNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenSeriesIsSteadyUptrend(self):
        result = score_formation(_price_series(_series(((70, 0.5),), start=100.0)))

        self.assertEqual(result.pattern, "none")
        self.assertEqual(result.stage, "none")
        self.assertEqual(result.grade, "none")
        self.assertEqual(result.score, 0.0)
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenSecondPeakExceedsTolerance(self):
        result = score_formation(
            _price_series(_series(REJECTED_SECOND_PEAK_LEGS))
        )

        self.assertEqual(result.pattern, "none")
        self.assertEqual(result.grade, "none")
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenSeriesIsShorterThanMinimumBars(self):
        result = score_formation(
            _price_series(_series(((40, 0.5),), start=100.0))
        )

        self.assertEqual(result.pattern, "none")
        self.assertEqual(result.stage, "none")
        self.assertEqual(result.grade, "none")
        self.assertEqual(result.score, 0.0)
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenCandlesAreEmpty(self):
        result = score_formation(_price_series(()))

        self.assertEqual(result.grade, "none")
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsFormingPatternWhenSeriesIsStale(self):
        candles = _series(FORMING_DOUBLE_TOP_LEGS)

        result = score_formation(_price_series(candles, status="stale"))

        self.assertEqual(result.pattern, "double_top")
        self.assertEqual(result.stage, "forming")
        self.assertNotEqual(result.grade, "none")


STALE_CONFIRMED_DOUBLE_TOP_LEGS = CONFIRMED_DOUBLE_TOP_LEGS + ((30, -0.3),)

INVALIDATED_DOUBLE_TOP_LEGS = CONFIRMED_DOUBLE_TOP_LEGS + (
    (8, 0.5),
    (30, 1.5),
)

DOWNTREND_BOUNCE_DOUBLE_TOP_LEGS = (
    (30, 1.0),
    (30, -1.2),
    (15, 0.6),
    (15, -0.6),
    (15, 0.6),
    (5, 0.0),
)

INVALIDATED_HEAD_SHOULDERS_LEGS = (
    (20, 1.0),
    (15, -0.8),
    (20, 1.2),
    (16, -1.25),
    (9, 1.0),
    (12, -1.2),
    (8, 0.5),
    (30, 1.5),
)


class StaleAndInvalidatedFormationTests(TestCase):
    def test_scoreFormationReturnsNoFormationWhenConfirmedBreakIsOld(self):
        result = score_formation(
            _price_series(_series(STALE_CONFIRMED_DOUBLE_TOP_LEGS))
        )

        self.assertEqual(result.pattern, "none")
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenPriceRalliesAboveDoubleTop(self):
        result = score_formation(
            _price_series(_series(INVALIDATED_DOUBLE_TOP_LEGS))
        )

        self.assertEqual(result.pattern, "none")
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenPriceRalliesAboveHead(self):
        result = score_formation(
            _price_series(_series(INVALIDATED_HEAD_SHOULDERS_LEGS))
        )

        self.assertEqual(result.pattern, "none")
        self.assertIsNone(result.evidence)

    def test_scoreFormationReturnsNoFormationWhenDoubleTopIsBounceInDowntrend(self):
        result = score_formation(
            _price_series(_series(DOWNTREND_BOUNCE_DOUBLE_TOP_LEGS))
        )

        self.assertEqual(result.pattern, "none")
        self.assertIsNone(result.evidence)


class BoundedEnumerationTests(TestCase):
    def test_scoreHeadShouldersReturnsPlantedFormingPatternWhenSeriesIsNoisy(self):
        candles = _noisy_candles()
        atr_value = atr(candles, ATR_PERIOD)
        pivots = find_pivots(candles, atr_value=atr_value, deviation=PIVOT_DEVIATION)
        self.assertGreater(len(pivots), 100)

        started = time.perf_counter()
        score_formation(_price_series(candles))
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 1.0)

        candidate = score_head_shoulders(
            pivots,
            atr_value=atr_value,
            tolerance=SHOULDER_TOLERANCE,
            min_separation=MIN_PIVOT_SEPARATION,
            last_index=len(candles) - 1,
        )

        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.pattern, "head_shoulders")
        self.assertEqual(candidate.stage, "forming")
        self.assertEqual(
            [pivot.index for pivot in candidate.evidence.pivots],
            list(PLANTED_HEAD_SHOULDERS_INDEXES),
        )


class ScoreSymbolCommandTests(TestCase):
    def test_scoreSymbolCommandReturnsGradedOutputWhenSeriesIsScoreable(self):
        score = FormationScore(
            pattern="double_top",
            stage="forming",
            grade="high",
            score=0.812,
            evidence=FormationEvidence(
                pivots=(
                    PivotRef(date=date(2024, 1, 2), price=100.0, kind="high"),
                ),
                neckline=98.5,
            ),
        )
        out = StringIO()

        with (
            patch(
                "detection.management.commands.score_symbol.fetch_daily_candles",
                return_value=PriceSeries(symbol="AAPL", candles=(), status="ok"),
            ),
            patch(
                "detection.management.commands.score_symbol.score_formation",
                return_value=score,
            ),
        ):
            call_command("score_symbol", "AAPL", stdout=out)

        output = out.getvalue()
        self.assertIn("grade=high", output)
        self.assertIn("pattern=double_top", output)
        self.assertIn("score=0.812", output)

    def test_scoreSymbolCommandReturnsReasonWhenFetchIsUnavailable(self):
        out = StringIO()

        with patch(
            "detection.management.commands.score_symbol.fetch_daily_candles",
            return_value=PriceUnavailable(symbol="AAPL", reason="not_configured"),
        ):
            call_command("score_symbol", "AAPL", stdout=out)

        self.assertIn("reason=not_configured", out.getvalue())


REALISTIC_SEED = 19
REALISTIC_SIGMA = 4.0
REALISTIC_TOTAL_BARS = 499

REALISTIC_FORMING_DOUBLE_TOP_LEGS = FORMING_DOUBLE_TOP_LEGS
REALISTIC_MARGINAL_FORMING_DOUBLE_TOP_LEGS = (
    (8, -0.3),
    (18, 0.85),
    (5, -0.34),
    (19, 0.40),
    (4, 0.0),
)
REALISTIC_CONFIRMED_DOUBLE_TOP_LEGS = CONFIRMED_DOUBLE_TOP_LEGS
REALISTIC_STALE_FORMING_DOUBLE_TOP_LEGS = FORMING_DOUBLE_TOP_LEGS + ((30, 0.0),)
REALISTIC_INVALIDATED_DOUBLE_TOP_LEGS = INVALIDATED_DOUBLE_TOP_LEGS
REALISTIC_DOWNTREND_BOUNCE_DOUBLE_TOP_LEGS = DOWNTREND_BOUNCE_DOUBLE_TOP_LEGS
REALISTIC_HEAD_SHOULDERS_LEGS = HEAD_SHOULDERS_LEGS
REALISTIC_NO_PATTERN_LEGS = ((60, 0.4),)


def _realistic_candles(planted_legs, *, seed=REALISTIC_SEED, sigma=REALISTIC_SIGMA):
    planted = (NOISY_RAMP_LEG, *planted_legs)
    planted_bars = sum(bars for bars, _ in planted)
    prefix_bars = REALISTIC_TOTAL_BARS - 1 - planted_bars
    return _noisy_candles(
        seed=seed,
        prefix_bars=prefix_bars,
        sigma=sigma,
        planted_legs=planted,
    )


class RealisticGradingTests(TestCase):
    def _grade(self, legs):
        return score_formation(_price_series(_realistic_candles(legs)))

    def test_plantedFixturesYieldGeometrySpecifiedPatternAndStage(self):
        forming = self._grade(REALISTIC_FORMING_DOUBLE_TOP_LEGS)
        self.assertEqual(forming.pattern, "double_top")
        self.assertEqual(forming.stage, "forming")

        marginal = self._grade(REALISTIC_MARGINAL_FORMING_DOUBLE_TOP_LEGS)
        self.assertEqual(marginal.pattern, "double_top")
        self.assertEqual(marginal.stage, "forming")

        confirmed = self._grade(REALISTIC_CONFIRMED_DOUBLE_TOP_LEGS)
        self.assertEqual(confirmed.pattern, "double_top")
        self.assertEqual(confirmed.stage, "confirmed")

        head_shoulders = self._grade(REALISTIC_HEAD_SHOULDERS_LEGS)
        self.assertEqual(head_shoulders.pattern, "head_shoulders")
        self.assertEqual(head_shoulders.stage, "forming")

    def test_textbookDoubleTopOutranksMarginalVariantOfSameFamily(self):
        textbook = self._grade(REALISTIC_FORMING_DOUBLE_TOP_LEGS)
        marginal = self._grade(REALISTIC_MARGINAL_FORMING_DOUBLE_TOP_LEGS)

        self.assertEqual(textbook.pattern, marginal.pattern)
        self.assertGreater(textbook.score, marginal.score)

    def test_saturatedGeometryReachesTopBandWhileMarginalDoesNot(self):
        # The double-top sub-score is a weighted sum of five components --
        # symmetry (0.30), prior-trend (0.20), retrace (0.20), separation
        # (0.15) and slope (0.15) -- each clamped to [0, 1]
        # (detection/patterns.py:301-359), so the maximum attainable sub-score
        # is the sum of the weights.  The textbook fixture is constructed so
        # every component saturates: its two peaks sit at the same price
        # (symmetry), its trough retraces far more than the ATR-scaled
        # reference (retrace), the prior confirmed low sits far below the
        # opening peak (prior trend) and the peaks are separated well past
        # twice the minimum (separation).  A weighted sum at that maximum can
        # only land in the top band, whatever the band floor is -- the claim is
        # derived from the documented geometry, not read from a test run.
        # The marginal fixture deliberately fails that saturation -- its second
        # peak is pushed toward the tolerance edge and its trough is shallow --
        # so its weighted sum is below the saturated maximum and it is not in
        # the top band.  No band constant is imported or asserted here.
        saturated = self._grade(REALISTIC_FORMING_DOUBLE_TOP_LEGS)
        self.assertEqual(saturated.grade, "high")

        marginal = self._grade(REALISTIC_MARGINAL_FORMING_DOUBLE_TOP_LEGS)
        self.assertNotEqual(marginal.grade, "high")

    def test_noisyNegativeFixturesReturnNoFormation(self):
        for legs in (
            REALISTIC_STALE_FORMING_DOUBLE_TOP_LEGS,
            REALISTIC_INVALIDATED_DOUBLE_TOP_LEGS,
            REALISTIC_DOWNTREND_BOUNCE_DOUBLE_TOP_LEGS,
            REALISTIC_NO_PATTERN_LEGS,
        ):
            with self.subTest(legs=legs):
                result = self._grade(legs)
                self.assertEqual(result.pattern, "none")
                self.assertIsNone(result.evidence)


# Worst-case timing sweep.  The costly input is a pivot-DENSE series, not a
# seed of noise: post-F1 a 500-bar high-sigma noise walk yields only ~100
# pivots and scores in ~1 ms, so it cannot exercise the enumeration bound.
# A two-bar zigzag whose swing clears the ATR-scaled pivot deviation carries
# ~250 confirmed pivots -- the input class that once burned a single score past
# the 3 s per-row HTTP knob (stock_guard/settings.py:202) via the unbounded
# nested enumeration (F1).  Such a series scores ~1-2 ms with the bound in
# place but ~4 s once it is removed, so this guard actually reddens on that
# regression.  The budget below is half that knob, so one choppy symbol can
# never consume the whole per-row allowance.  Several distinct seeds are
# required so the guard cannot pass on one lucky seed.
WORST_CASE_SEEDS = (1, 2, 3, 4, 5)
WORST_CASE_BUDGET_SECONDS = 1.5


def _worst_case_candles(seed=1):
    amplitude = 2.5 + 0.1 * seed
    legs = tuple(
        (2, amplitude if position % 2 == 0 else -amplitude)
        for position in range(250)
    )
    return _series(legs)


class WorstCaseTimingTests(TestCase):
    def test_worstCaseSeriesScoresWithinBudgetForEverySeed(self):
        for seed in WORST_CASE_SEEDS:
            with self.subTest(seed=seed):
                candles = _worst_case_candles(seed)

                started = time.perf_counter()
                score_formation(_price_series(candles))
                elapsed = time.perf_counter() - started

                self.assertLess(
                    elapsed,
                    WORST_CASE_BUDGET_SECONDS,
                    f"seed {seed} took {elapsed:.3f}s",
                )
