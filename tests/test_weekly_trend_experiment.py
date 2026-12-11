import datetime as dt
import unittest

from backtest.weekly_trend_experiment import (
    alignment_bucket, classify_weekly_structure, confirmed_pivots,
)


def weekly_bar(day, high, low):
    return {"time": day, "open": (high + low) / 2, "high": high,
            "low": low, "close": (high + low) / 2}


class WeeklyTrendExperimentTests(unittest.TestCase):
    def test_bearish_requires_two_lower_confirmed_highs_and_lows(self):
        bars = [
            weekly_bar("2026-01-05", 110, 90),
            weekly_bar("2026-01-12", 115, 92),
            weekly_bar("2026-01-19", 108, 88),
            weekly_bar("2026-01-26", 112, 90),
            weekly_bar("2026-02-02", 105, 84),
            weekly_bar("2026-02-09", 109, 86),
            weekly_bar("2026-02-16", 102, 80),
            weekly_bar("2026-02-23", 106, 82),
            weekly_bar("2026-03-02", 100, 76),
        ]
        result = classify_weekly_structure(
            bars, dt.datetime(2026, 3, 10, tzinfo=dt.timezone.utc), wing=1
        )
        self.assertEqual(result["trend"], "bearish")

    def test_unconfirmed_right_side_pivot_is_not_used(self):
        bars = [
            weekly_bar("2026-01-05", 100, 90),
            weekly_bar("2026-01-12", 110, 85),
            weekly_bar("2026-01-19", 105, 88),
        ]
        # The middle bar is not usable until the right-side weekly candle closes.
        early = confirmed_pivots(
            bars, dt.datetime(2026, 1, 25, tzinfo=dt.timezone.utc), "high", wing=1
        )
        late = confirmed_pivots(
            bars, dt.datetime(2026, 1, 27, tzinfo=dt.timezone.utc), "high", wing=1
        )
        self.assertEqual(len(early), 0)
        self.assertEqual(len(late), 1)

    def test_demand_against_bearish_weekly_is_countertrend(self):
        self.assertEqual(alignment_bucket("DEMAND", "bearish"), "countertrend")
        self.assertEqual(alignment_bucket("SUPPLY", "bearish"), "aligned")

    def test_mixed_or_unknown_trend_is_neutral(self):
        self.assertEqual(alignment_bucket("DEMAND", "range_or_mixed"), "neutral_or_unknown")
        self.assertEqual(alignment_bucket("SUPPLY", "unknown"), "neutral_or_unknown")


if __name__ == "__main__":
    unittest.main()
