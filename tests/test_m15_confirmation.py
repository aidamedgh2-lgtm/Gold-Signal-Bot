import unittest

from services.m15_confirmation import (
    evaluate_m15_engulfing_confirmation,
    find_first_m15_engulfing_confirmation,
)


class M15EngulfingConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 10:00:00",
        }

    def test_bullish_engulfing_touches_demand_and_closes_above(self):
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 101.0, "high": 101.2, "low": 100.4, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 102.0, "low": 100.2, "close": 101.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, self.zone)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["direction"], "BUY")
        self.assertEqual(result["confirmation_close"], 101.5)

    def test_bearish_engulfing_touches_supply_and_closes_below(self):
        zone = dict(self.zone, direction="SUPPLY", low=100.0, high=101.0)
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 100.5, "high": 100.8, "low": 100.1, "close": 100.6},
            {"time": "2026-01-01 10:30:00", "open": 100.7, "high": 101.2, "low": 99.0, "close": 99.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, zone)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["direction"], "SELL")

    def test_no_confirmation_when_candle_does_not_touch_zone(self):
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 102.0, "high": 102.2, "low": 101.2, "close": 101.5},
            {"time": "2026-01-01 10:30:00", "open": 101.4, "high": 103.0, "low": 101.3, "close": 102.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, self.zone)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "engulfing_pattern_did_not_touch_zone")

    def test_zone_touch_on_previous_candle_then_closed_engulfing_confirms(self):
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 101.0, "high": 101.1, "low": 100.2, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 102.0, "low": 101.1, "close": 101.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, self.zone)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["direction"], "BUY")

    def test_chronological_scan_returns_first_confirmation_after_checkpoint(self):
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 101.0, "high": 101.2, "low": 100.4, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 102.0, "low": 100.2, "close": 101.5},
            {"time": "2026-01-01 10:45:00", "open": 102.0, "high": 102.2, "low": 100.4, "close": 101.0},
            {"time": "2026-01-01 11:00:00", "open": 100.9, "high": 102.5, "low": 100.2, "close": 102.2},
        ]
        result = find_first_m15_engulfing_confirmation(
            bars, self.zone, after_time="2026-01-01 10:30:00"
        )
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["candle_time"], "2026-01-01 11:00:00")

    def test_previous_pattern_candle_must_also_be_after_zone_origin(self):
        zone = dict(self.zone, origin_start="2026-01-01 10:20:00")
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 101.0, "high": 101.1, "low": 100.2, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 102.0, "low": 100.2, "close": 101.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, zone)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "pattern_candles_not_after_zone_origin")

    def test_closed_engulfing_inside_zone_is_not_given_an_extra_close_filter(self):
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 100.8, "high": 101.0, "low": 100.4, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 101.0, "low": 100.2, "close": 100.9},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, self.zone)
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["reason"], "closed_m15_engulfing_rejection_confirmed")

    def test_no_confirmation_when_candle_is_before_zone_origin(self):
        zone = dict(self.zone, origin_start="2026-01-01 10:45:00")
        bars = [
            {"time": "2026-01-01 10:15:00", "open": 101.0, "high": 101.2, "low": 100.4, "close": 100.5},
            {"time": "2026-01-01 10:30:00", "open": 100.4, "high": 102.0, "low": 100.2, "close": 101.5},
        ]
        result = evaluate_m15_engulfing_confirmation(bars, zone)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "pattern_candles_not_after_zone_origin")


if __name__ == "__main__":
    unittest.main()
