import unittest

from services.pdf_target_selection import choose_prior_opposing_destination
from backtest.pdf_replay_execution import _target_for


class SharedTargetSelectionParityTests(unittest.TestCase):
    def setUp(self):
        self.source = {
            "tf": "H1", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        self.history = {
            "H1": [{"time": "2026-01-01 00:00:00", "low": 100.0, "high": 101.0}],
            "M15": [
                {"time": "2026-01-01 01:00:00", "low": 101.5, "high": 101.9},
                {"time": "2026-01-01 01:15:00", "low": 102.0, "high": 103.0},
                {"time": "2026-01-01 01:30:00", "low": 103.0, "high": 104.0},
                {"time": "2026-01-01 01:45:00", "low": 100.5, "high": 101.5},
                {"time": "2026-01-01 02:00:00", "low": 105.0, "high": 106.0},
            ],
        }
        self.first = {
            "status": "VISUAL_REVIEW_AGREED", "tf": "M15",
            "direction": "SUPPLY", "low": 102.0, "high": 103.0,
            "origin_start": "2025-12-31 23:45:00",
        }
        self.later = {
            "status": "VISUAL_REVIEW_AGREED", "tf": "M15",
            "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2026-01-01 01:00:00",
        }

    def _replay(self, candidates, diagnostics=None, allow_single_model=False):
        return _target_for(
            self.source, candidates, self.history["M15"], self.history,
            "2026-01-01 02:00:00", "first_reached_opposing_zone",
            diagnostics=diagnostics, allow_single_model=allow_single_model,
        )

    def test_live_and_replay_choose_identical_first_reached_zone_not_farthest(self):
        live_diagnostics = []
        live = choose_prior_opposing_destination(
            self.source, [self.first, self.later], self.history,
            checkpoint_time="2026-01-01 02:00:00", diagnostics=live_diagnostics,
        )
        replay = self._replay([self.first, self.later])
        self.assertIs(live, self.first, live_diagnostics)
        self.assertIs(replay, self.first)
        self.assertEqual(live, replay)
        self.assertNotIn("target_levels", replay)

    def test_live_and_replay_both_reject_distinct_targets_touched_in_same_candle(self):
        conflict_a = dict(self.first, low=102.0, high=103.0)
        conflict_b = dict(self.first, low=102.5, high=103.5, origin_start="2025-12-31 23:30:00")
        bars = dict(self.history)
        bars["M15"] = [
            self.history["M15"][0],
            {"time": "2026-01-01 01:15:00", "low": 102.0, "high": 103.5},
            *self.history["M15"][2:],
        ]
        live = choose_prior_opposing_destination(
            self.source, [conflict_a, conflict_b], bars,
            checkpoint_time="2026-01-01 02:00:00",
        )
        replay = _target_for(
            self.source, [conflict_a, conflict_b], bars["M15"], bars,
            "2026-01-01 02:00:00", "first_reached_opposing_zone",
        )
        self.assertIsNone(live)
        self.assertIsNone(replay)

    def test_single_model_statuses_are_blocked_by_default_and_allowed_only_in_opt_in(self):
        single = dict(self.first, status="SINGLE_MODEL_HISTORICAL_ACCEPTED")
        self.assertIsNone(choose_prior_opposing_destination(
            self.source, [single], self.history,
            checkpoint_time="2026-01-01 02:00:00",
        ))
        self.assertIsNone(self._replay([single]))
        self.assertIs(choose_prior_opposing_destination(
            self.source, [single], self.history,
            checkpoint_time="2026-01-01 02:00:00", allow_single_model=True,
        ), single)
        self.assertIs(self._replay([single], allow_single_model=True), single)

    def test_standard_mode_requires_visual_review_agreed(self):
        unresolved = dict(self.first, status="VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED")
        self.assertIsNone(choose_prior_opposing_destination(
            self.source, [unresolved], self.history,
            checkpoint_time="2026-01-01 02:00:00",
        ))
        self.assertIsNone(self._replay([unresolved]))


if __name__ == "__main__":
    unittest.main()
