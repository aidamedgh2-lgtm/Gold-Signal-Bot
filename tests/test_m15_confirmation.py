import unittest
from services.m15_confirmation import evaluate_m15_confirmation, find_first_m15_confirmation

class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.zone={"direction":"DEMAND","low":100.0,"high":101.0,"origin_start":"2026-01-01 10:00:00"}

    def test_engulfing_is_supported_not_mandatory(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":101.0,"high":101.2,"low":100.4,"close":100.5},
          {"time":"2026-01-01 10:30:00","open":100.4,"high":102.0,"low":100.2,"close":101.5}]
        r=evaluate_m15_confirmation(bars,self.zone)
        self.assertTrue(r["confirmed"])
        self.assertIn("BULLISH_ENGULFING",r["confirmation_types"])
        self.assertEqual(r["confirmation_close"],101.5)

    def test_rejection_wick_is_supported(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":100.8,"high":101.0,"low":100.0,"close":100.9},
          {"time":"2026-01-01 10:30:00","open":100.8,"high":101.0,"low":99.8,"close":100.9}]
        r=evaluate_m15_confirmation(bars,self.zone)
        self.assertTrue(r["confirmed"])
        self.assertIn("BULLISH_REJECTION_WICK",r["confirmation_types"])

    def test_doji_follow_through_is_supported(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":100.5,"high":101.0,"low":100.0,"close":100.52},
          {"time":"2026-01-01 10:30:00","open":100.6,"high":101.4,"low":100.2,"close":101.2}]
        r=evaluate_m15_confirmation(bars,self.zone)
        self.assertTrue(r["confirmed"])
        self.assertIn("DOJI_OR_STAR_BULLISH_FOLLOW_THROUGH",r["confirmation_types"])

    def test_structure_break_is_supported(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":100.7,"high":101.0,"low":100.0,"close":100.8},
          {"time":"2026-01-01 10:30:00","open":100.8,"high":101.2,"low":100.4,"close":100.9},
          {"time":"2026-01-01 10:45:00","open":100.9,"high":102.0,"low":100.7,"close":101.8}]
        r=evaluate_m15_confirmation(bars,self.zone)
        self.assertTrue(r["confirmed"])
        self.assertIn("BULLISH_STRUCTURE_BREAK",r["confirmation_types"])

    def test_no_confirmation_without_zone_return(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":102,"high":103,"low":101.5,"close":102.5},
          {"time":"2026-01-01 10:30:00","open":102.5,"high":103.5,"low":102,"close":103}]
        r=evaluate_m15_confirmation(bars,self.zone)
        self.assertFalse(r["confirmed"])

    def test_base_candles_are_not_mistaken_for_a_post_origin_retest(self):
        zone = dict(self.zone, tf="H1", origin_end="2026-01-01 10:30:00", origin_end_close="2026-01-01 11:30:00")
        bars = [
            {"time":"2026-01-01 10:15:00","open":101.7,"high":102.0,"low":100.5,"close":101.5},
            {"time":"2026-01-01 10:30:00","open":101.8,"high":102.0,"low":100.6,"close":101.2},
            {"time":"2026-01-01 10:45:00","open":101.1,"high":102.2,"low":101.05,"close":102.0},
        ]
        result = evaluate_m15_confirmation(bars, zone)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "not_enough_post_origin_closed_candles")

    def test_pre_checkpoint_touch_cannot_authorize_post_checkpoint_confirmation(self):
        zone = dict(self.zone, tf="H1", origin_end="2026-01-01 10:00:00", origin_end_close="2026-01-01 11:00:00")
        bars = [
            {"time":"2026-01-01 11:00:00","open":101.5,"high":102.0,"low":100.5,"close":101.7},
            {"time":"2026-01-01 13:15:00","open":102.0,"high":103.0,"low":101.8,"close":102.8},
        ]
        result = find_first_m15_confirmation(bars, zone, after_time="2026-01-01 13:00:00")
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "price_has_not_returned_to_zone")

    def test_single_post_origin_rejection_candle_can_confirm(self):
        zone = dict(self.zone, tf="H1", origin_end="2026-01-01 10:00:00", origin_end_close="2026-01-01 11:00:00")
        bars = [
            {"time":"2026-01-01 10:45:00","open":101.0,"high":101.4,"low":100.8,"close":101.1},
            {"time":"2026-01-01 11:00:00","open":100.7,"high":101.0,"low":99.8,"close":100.8},
        ]
        result = evaluate_m15_confirmation(bars, zone)
        self.assertTrue(result["confirmed"])
        self.assertIn("BULLISH_REJECTION_WICK", result["confirmation_types"])

    def test_post_checkpoint_retest_is_not_expired_by_arbitrary_five_bar_window(self):
        zone = dict(self.zone, tf="H1", origin_end="2026-01-01 09:00:00", origin_end_close="2026-01-01 10:00:00")
        bars = [
            {"time":"2026-01-01 10:00:00","open":101.0,"high":101.2,"low":100.5,"close":100.7},
            {"time":"2026-01-01 10:15:00","open":101.0,"high":102.0,"low":100.6,"close":101.8},
            {"time":"2026-01-01 10:30:00","open":101.8,"high":102.2,"low":101.6,"close":102.0},
            {"time":"2026-01-01 10:45:00","open":102.0,"high":102.4,"low":101.8,"close":102.2},
            {"time":"2026-01-01 11:00:00","open":102.2,"high":102.5,"low":102.0,"close":102.3},
            {"time":"2026-01-01 11:15:00","open":102.3,"high":102.6,"low":102.1,"close":102.4},
            {"time":"2026-01-01 11:30:00","open":102.4,"high":102.7,"low":102.2,"close":102.5},
            {"time":"2026-01-01 11:45:00","open":102.5,"high":102.7,"low":101.0,"close":102.6},
        ]
        result = find_first_m15_confirmation(bars, zone, after_time="2026-01-01 10:00:00")
        self.assertTrue(result["confirmed"])
        self.assertEqual(result["candle_time"], "2026-01-01 11:45:00")

    def test_supply_confirmation_direction(self):
        zone=dict(self.zone,direction="SUPPLY",low=100,high=101)
        bars=[
          {"time":"2026-01-01 10:15:00","open":100.2,"high":101.2,"low":100.1,"close":100.3},
          {"time":"2026-01-01 10:30:00","open":100.8,"high":101.2,"low":100.0,"close":100.1}]
        r=evaluate_m15_confirmation(bars,zone)
        self.assertTrue(r["confirmed"])
        self.assertEqual(r["direction"],"SELL")

    def test_chronological_scan_uses_first_confirmation_after_checkpoint(self):
        bars=[
          {"time":"2026-01-01 10:15:00","open":101,"high":101.2,"low":100.2,"close":100.5},
          {"time":"2026-01-01 10:30:00","open":100.4,"high":102,"low":100.2,"close":101.5},
          {"time":"2026-01-01 10:45:00","open":101.5,"high":102,"low":100.2,"close":101.7}]
        r=find_first_m15_confirmation(bars,self.zone,after_time="2026-01-01 10:15:00")
        self.assertTrue(r["confirmed"])
        self.assertEqual(r["candle_time"],"2026-01-01 10:30:00")



    def _legacy_find(self, bars, zone, after_time=None):
        from services.m15_confirmation import _utc
        last_reason = "no_closed_m15_confirmation_after_checkpoint"
        for index in range(len(bars)):
            stamp = str(bars[index].get("time", ""))
            if after_time is not None and _utc(stamp) < _utc(after_time):
                continue
            result = evaluate_m15_confirmation(bars[:index+1], zone, not_before_time=after_time)
            if result.get("confirmed") and result.get("candle_time") == stamp:
                return result
            last_reason = result.get("reason", last_reason)
        return {"confirmed": False, "reason": last_reason}

    def test_linear_scan_matches_legacy_results_on_representative_cases(self):
        cases = [
            ([{"time":"2026-01-01 10:15:00","open":101.0,"high":101.2,"low":100.4,"close":100.5},
              {"time":"2026-01-01 10:30:00","open":100.4,"high":102.0,"low":100.2,"close":101.5},
              {"time":"2026-01-01 10:45:00","open":101.5,"high":102.0,"low":100.2,"close":101.7}],
             dict(self.zone), "2026-01-01 10:15:00"),
            ([{"time":"2026-01-01 10:15:00","open":100.2,"high":101.2,"low":100.1,"close":100.3},
              {"time":"2026-01-01 10:30:00","open":100.8,"high":101.2,"low":100.0,"close":100.1}],
             dict(self.zone, direction="SUPPLY"), None),
            ([{"time":"2026-01-01 10:15:00","open":102,"high":103,"low":101.5,"close":102.5},
              {"time":"2026-01-01 10:30:00","open":102.5,"high":103.5,"low":102,"close":103}],
             dict(self.zone), "2026-01-01 10:00:00"),
        ]
        for bars, zone, after_time in cases:
            with self.subTest(direction=zone["direction"], after_time=after_time):
                self.assertEqual(
                    find_first_m15_confirmation(bars, zone, after_time),
                    self._legacy_find(bars, zone, after_time),
                )

    def test_linear_scan_processes_6200_candles_under_one_second(self):
        from datetime import datetime, timedelta
        import time
        start = datetime(2026, 1, 1, 10, 15)
        bars = []
        for index in range(6200):
            stamp = start + timedelta(minutes=15 * index)
            bars.append({
                "time": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": 103.0, "high": 104.0, "low": 102.0, "close": 103.2,
            })
        started = time.perf_counter()
        result = find_first_m15_confirmation(bars, self.zone)
        elapsed = time.perf_counter() - started
        self.assertFalse(result["confirmed"])
        self.assertLess(elapsed, 1.0, f"6200-candle scan took {elapsed:.3f}s")

if __name__=="__main__": unittest.main()
