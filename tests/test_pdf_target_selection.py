import unittest

from services.pdf_target_selection import choose_prior_opposing_destination


class PdfTargetSelectionTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "tf": "H1", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 10:00:00",
        }
        self.bars = {
            "H1": [
                {"time": "2026-01-01 10:00:00", "low": 100.0, "high": 101.0},
                {"time": "2026-01-01 11:00:00", "low": 101.5, "high": 103.0},
                {"time": "2026-01-01 12:00:00", "low": 102.5, "high": 103.5},
                {"time": "2026-01-01 13:00:00", "low": 104.0, "high": 106.0},
                {"time": "2026-01-01 14:00:00", "low": 100.5, "high": 102.0},
                {"time": "2026-01-01 15:00:00", "low": 99.0, "high": 101.0},
                {"time": "2026-01-01 16:00:00", "low": 110.0, "high": 112.0},
            ]
        }

    def test_selects_first_opposing_zone_actually_reached_before_return(self):
        first = {
            "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
            "low": 104.0, "high": 105.0, "origin_start": "2026-01-01 11:00:00",
        }
        second = {
            "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
            "low": 102.0, "high": 103.0, "origin_start": "2026-01-01 11:00:00",
        }
        # Both zones are touched, but the second is reached earlier in the path.
        selected = choose_prior_opposing_destination(self.zone, [first, second], self.bars)
        self.assertIs(selected, second)

    def test_accepts_preexisting_opposing_zone_reached_after_source_origin(self):
        prior = {
            "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
            "low": 104.0, "high": 105.0, "origin_start": "2025-12-31 09:00:00",
        }
        self.assertIs(choose_prior_opposing_destination(self.zone, [prior], self.bars), prior)

    def test_multicandle_zone_starts_impulse_after_base_end(self):
        demand = {"tf":"H4","direction":"DEMAND","low":100.0,"high":101.0,
                  "origin_start":"2026-01-01 00:00:00","origin_end":"2026-01-01 08:00:00"}
        supply = {"status":"VISUAL_REVIEW_AGREED","direction":"SUPPLY","low":104.0,"high":105.0,
                  "origin_start":"2025-12-31 00:00:00","origin_end":"2025-12-31 04:00:00"}
        bars = {"H4":[
            {"time":"2026-01-01 00:00:00","low":100,"high":101},
            {"time":"2026-01-01 04:00:00","low":100,"high":101},
            {"time":"2026-01-01 08:00:00","low":100,"high":101},
            {"time":"2026-01-01 12:00:00","low":102,"high":103},
            {"time":"2026-01-01 16:00:00","low":104,"high":105}]}
        self.assertIs(choose_prior_opposing_destination(demand,[supply],bars),supply)

    def test_supply_uses_previously_reached_demand_destination(self):
        supply = {"tf":"H1","direction":"SUPPLY","low":109.0,"high":110.0,"origin_start":"2026-01-01 10:00:00"}
        bars = {"H1":[
            {"time":"2026-01-01 10:00:00","low":109,"high":110},
            {"time":"2026-01-01 11:00:00","low":106,"high":108},
            {"time":"2026-01-01 12:00:00","low":108,"high":109},
            {"time":"2026-01-01 13:00:00","low":109.5,"high":110.5}]}
        demand = {"status":"VISUAL_REVIEW_AGREED","direction":"DEMAND","low":106.0,"high":108.0,"origin_start":"2025-12-31 09:00:00"}
        self.assertIs(choose_prior_opposing_destination(supply,[demand],bars),demand)

    def test_ignores_opposing_zone_never_reached(self):
        unreachable = {
            "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
            "low": 110.0, "high": 111.0, "origin_start": "2026-01-01 11:00:00",
        }
        self.assertIsNone(choose_prior_opposing_destination(self.zone, [unreachable], self.bars))

    def test_ignores_zone_reached_only_after_source_zone_return(self):
        late = {
            "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
            "low": 110.0, "high": 111.0, "origin_start": "2026-01-01 11:00:00",
        }
        self.assertIsNone(choose_prior_opposing_destination(self.zone, [late], self.bars))

    def test_same_candle_touch_of_distinct_targets_is_ambiguous(self):
        bars = dict(self.bars)
        bars["H1"] = [
            self.bars["H1"][0],
            self.bars["H1"][1],
            {"time":"2026-01-01 12:00:00","low":102.0,"high":105.0},
            *self.bars["H1"][3:],
        ]
        first = {"status":"VISUAL_REVIEW_AGREED","direction":"SUPPLY","low":102.0,"high":103.0,"origin_start":"2026-01-01 11:00:00"}
        second = {"status":"VISUAL_REVIEW_AGREED","direction":"SUPPLY","low":104.0,"high":105.0,"origin_start":"2026-01-01 11:00:00"}
        self.assertIsNone(choose_prior_opposing_destination(self.zone,[first,second],bars))

    def test_requires_source_origin_in_timeframe_history(self):
        self.assertIsNone(choose_prior_opposing_destination(
            dict(self.zone, origin_start="2025-12-31 10:00:00"), [], self.bars
        ))


if __name__ == "__main__":
    unittest.main()
