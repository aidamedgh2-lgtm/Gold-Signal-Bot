import unittest

from backtest.pdf_replay_execution import (
    evaluate_replay_checkpoint, summarize_replay_execution, _target_for,
)


class PdfReplayExecutionTests(unittest.TestCase):
    def setUp(self):
        self.checkpoint = "2026-01-03 13:00:00"
        self.records = [
            {
                "tf": "H4", "status": "VISUAL_REVIEW_AGREED", "direction": "DEMAND",
                "low": 100.0, "high": 101.0, "origin_start": "2026-01-01 00:00:00",
                "planned_entry": 100.5, "planned_stop": 99.5,
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "", "review_independent": True, "zone_boundary_agreement": "agree",
            },
            {
                "tf": "M15", "status": "VISUAL_REVIEW_AGREED", "direction": "DEMAND",
                "low": 100.2, "high": 100.8, "origin_start": "2026-01-01 01:00:00",
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "", "review_independent": True, "zone_boundary_agreement": "agree",
            },
            {
                "tf": "H1", "status": "VISUAL_REVIEW_AGREED", "direction": "SUPPLY",
                "low": 108.0, "high": 109.0, "origin_start": "2026-01-02 00:00:00",
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "", "review_independent": True, "zone_boundary_agreement": "agree",
            },
        ]
        self.closed = {
            "H4": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
            ],
            "D1": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-02 00:00:00", "low": 102, "high": 103},
                {"time": "2026-01-03 00:00:00", "low": 102, "high": 103},
            ],
            "M15": [
                {"time": "2026-01-01 00:00:00", "open": 100.2, "high": 101, "low": 100, "close": 100.5},
                {"time": "2026-01-01 00:15:00", "open": 102.1, "high": 103, "low": 102, "close": 102.5},
                {"time": "2026-01-02 01:00:00", "open": 108, "high": 109, "low": 107.5, "close": 108.5},
            ],
            "H1": [
                {"time": "2026-01-02 00:00:00", "low": 108, "high": 109},
            ],
        }
        self.m15 = [
            # Touch and valid bullish engulfing close before the checkpoint.
            {"time": "2026-01-03 12:00:00", "open": 102, "high": 103, "low": 100.5, "close": 101},
            {"time": "2026-01-03 12:15:00", "open": 100.7, "high": 101.5, "low": 99.6, "close": 101.2},
            # Bars strictly after confirmation close are available for simulation.
            {"time": "2026-01-03 12:30:00", "open": 101.2, "high": 103, "low": 100.4, "close": 101.5},
            {"time": "2026-01-03 12:45:00", "open": 101.5, "high": 109, "low": 100.2, "close": 108.5},
        ]
        self.closed["M15"].extend(self.m15[:2])

    def test_target_policy_must_be_explicit(self):
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "incomplete")
        self.assertEqual(h4["evaluation"]["reason"], "prior_opposing_destination_missing")

    def test_reached_opposing_target_flows_into_forward_simulator(self):
        future = self.m15 + [
            {"time":"2026-01-03 13:00:00","open":102.0,"high":103.0,"low":100.5,"close":100.7},
            {"time":"2026-01-03 13:15:00","open":100.5,"high":102.5,"low":100.0,"close":102.2},
            {"time":"2026-01-03 13:30:00","open":102.2,"high":109.5,"low":102.0,"close":109.0},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=future, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertEqual(h4["evaluation"]["order_type"], "BUY_LIMIT")
        self.assertEqual(h4["evaluation"]["entry"], 101.0)
        self.assertEqual(h4["simulation"]["status"], "WIN")


    def test_prior_checkpoint_opposing_zone_can_be_used_as_target(self):
        source = [self.records[0], self.records[1]]
        prior_target = dict(self.records[2])
        prior_target["checkpoint"] = 1
        closed = dict(self.closed)
        closed["M15"] = self.closed["M15"] + [
            {"time": "2026-01-02 01:00:00", "low": 108.2, "high": 109.2},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=source, closed_bars_by_tf=closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            historical_candidate_records=[prior_target],
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["target_origin"], prior_target["origin_start"])
        self.assertEqual(h4["evaluation"]["status"], "eligible")

    def test_gemini_single_provider_candidate_is_scored_and_keeps_non_independent_label(self):
        records = [dict(row) for row in self.records]
        records[0]["status"] = "GEMINI_SINGLE_PROVIDER_ACCEPTED"
        records[0]["review_independent"] = False
        prior_target = dict(records[2])
        prior_target["status"] = "GEMINI_SINGLE_PROVIDER_ACCEPTED"
        prior_target["review_independent"] = False
        outcomes = evaluate_replay_checkpoint(
            records=records[:2], closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            allow_single_model_targets=True,
            historical_candidate_records=[prior_target],
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["target_origin"], prior_target["origin_start"])
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertFalse(h4["evaluation"]["visual_review"]["review_independent"])

    def test_single_model_historical_candidate_flows_through_m15_rr_and_simulator(self):
        records = [dict(row) for row in self.records]
        records[0]["status"] = "SINGLE_MODEL_HISTORICAL_ACCEPTED"
        records[0]["review_independent"] = False
        records[0]["zone_boundary_agreement"] = "single_model_only"
        prior_target = dict(records[2])
        prior_target["status"] = "SINGLE_MODEL_HISTORICAL_ACCEPTED"
        prior_target["review_independent"] = False
        future = self.m15 + [
            {"time":"2026-01-03 13:15:00","open":102.0,"high":103.0,"low":100.5,"close":101.5},
            {"time":"2026-01-03 13:30:00","open":101.5,"high":109.5,"low":101.0,"close":109.0},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=records[:2], closed_bars_by_tf=self.closed,
            future_m15_bars=future, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            allow_single_model_targets=True,
            historical_candidate_records=[prior_target],
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertGreaterEqual(h4["evaluation"]["risk_reward"], 2.0)
        self.assertTrue(h4["m15_confirmation"]["confirmed"])
        self.assertEqual(h4["m15_confirmation"]["candle_time"], "2026-01-03 13:30:00")
        self.assertTrue(h4["m15_confirmation_before_checkpoint_research_only"]["confirmed"])
        self.assertEqual(h4["simulation"]["status"], "WIN")
        self.assertFalse(h4["evaluation"]["visual_review"]["review_independent"])
        self.assertEqual(
            h4["evaluation"]["visual_review"]["review_status"],
            "SINGLE_MODEL_HISTORICAL_ACCEPTED",
        )

    def test_single_model_unknown_approach_computes_rr_but_never_simulates(self):
        records = [dict(row) for row in self.records]
        records[0]["status"] = "SINGLE_MODEL_HISTORICAL_ACCEPTED"
        records[0]["review_independent"] = False
        records[0]["zone_boundary_agreement"] = "single_model_only"
        records[0]["approach"] = "uncertain"
        prior_target = dict(records[2])
        prior_target["status"] = "SINGLE_MODEL_HISTORICAL_ACCEPTED"
        outcomes = evaluate_replay_checkpoint(
            records=records[:2], closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            allow_single_model_targets=True,
            historical_candidate_records=[prior_target],
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "incomplete")
        self.assertEqual(h4["evaluation"]["reason"], "approach_unresolved")
        self.assertGreaterEqual(h4["evaluation"]["risk_reward"], 2.0)
        self.assertIsNone(h4["evaluation"]["score"])
        self.assertIsNone(h4["simulation"])

    def test_gemini_disagreement_and_unavailable_records_are_not_execution_candidates(self):
        records = [dict(row) for row in self.records]
        records[0]["status"] = "GEMINI_SINGLE_PROVIDER_DISAGREES"
        records[1]["status"] = "REVIEW_UNAVAILABLE"
        outcomes = evaluate_replay_checkpoint(
            records=records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        self.assertNotIn("H4", [row["timeframe"] for row in outcomes])
        self.assertNotIn("M15", [row["timeframe"] for row in outcomes])

    def test_missing_cost_blocks_simulation_not_score(self):
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=None,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["simulation"]["status"], "BLOCKED_COST_MODEL_MISSING")

    def test_historical_replay_passes_dynamic_mtf_tolerance_to_engine(self):
        records = [dict(row) for row in self.records]
        records[0]["reference_candle_range"] = 10.0
        records[1]["low"] = 101.4
        records[1]["high"] = 102.0
        records[1]["reference_candle_range"] = 10.0
        exact = evaluate_replay_checkpoint(
            records=records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        tolerant = evaluate_replay_checkpoint(
            records=records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            mtf_tolerance_alpha=0.10, mtf_tolerance_method="mean",
        )
        exact_h4 = next(row for row in exact if row["timeframe"] == "H4")
        tolerant_h4 = next(row for row in tolerant if row["timeframe"] == "H4")
        self.assertEqual(exact_h4["evaluation"]["mtf"]["points"], 0)
        self.assertEqual(tolerant_h4["evaluation"]["mtf"]["points"], 1)
        self.assertEqual(tolerant_h4["evaluation"]["score"], exact_h4["evaluation"]["score"] + 1)

    def test_replay_requires_explicit_independent_review_metadata(self):
        records = [dict(row) for row in self.records]
        records[0]["review_independent"] = False
        outcomes = evaluate_replay_checkpoint(
            records=records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "incomplete")
        self.assertEqual(h4["evaluation"]["reason"], "independent_visual_review_missing")

    def test_score_9_pending_order_does_not_require_m15_confirmation(self):
        no_engulfing = [
            self.m15[0],
            {"time": "2026-01-03 12:00:00", "open": 102, "high": 103, "low": 100.5, "close": 102},
            {"time": "2026-01-03 12:15:00", "open": 102, "high": 103, "low": 100.5, "close": 101.5},
            # No valid confirmation is present in this negative fixture.

        ]
        closed_without_confirmation = dict(self.closed)
        closed_without_confirmation["M15"] = self.closed["M15"][:-2]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=closed_without_confirmation,
            future_m15_bars=no_engulfing, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["order_type"], "BUY_LIMIT")
        self.assertFalse(h4["m15_confirmation"]["confirmed"])
        self.assertEqual(h4["simulation"]["status"], "NO_FORWARD_DATA")

    def test_target_is_selected_by_first_price_touch_not_creation_time(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        earlier_created_but_later_reached = {
            "direction": "SUPPLY", "low": 105.0, "high": 106.0,
            "origin_start": "2026-01-02 00:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        later_created_but_first_reached = {
            "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2026-01-02 12:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        bars = [
            {"time": "2026-01-03 09:00:00", "low": 103.2, "high": 103.8},
            {"time": "2026-01-03 10:00:00", "low": 105.2, "high": 105.8},
        ]
        selected = _target_for(
            demand, [earlier_created_but_later_reached, later_created_but_first_reached],
            bars, {"H4": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
            ]}, "2026-01-03 23:00:00", "first_reached_opposing_zone",
        )
        self.assertEqual(selected["origin_start"], "2026-01-02 12:00:00")
        self.assertNotIn("target_levels", selected)

    def test_target_path_skips_initial_departure_candles_that_overlap_origin_zone(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00", "origin_end": "2026-01-01 00:00:00",
        }
        supply = {
            "tf": "H1", "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2026-01-01 06:00:00", "origin_end": "2026-01-01 06:00:00",
            "origin_end_close": "2026-01-01 07:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        source_bars = {"H4": [
            {"time":"2026-01-01 00:00:00","low":100,"high":101},
            {"time":"2026-01-01 04:00:00","low":100.5,"high":102},
            {"time":"2026-01-01 08:00:00","low":102,"high":103},
            {"time":"2026-01-01 12:00:00","low":103,"high":105},
            {"time":"2026-01-01 16:00:00","low":100.5,"high":102},
        ]}
        execution_bars = [
            {"time":"2026-01-01 10:00:00","low":103.2,"high":103.8},
        ]
        selected = _target_for(
            demand, [supply], execution_bars, source_bars,
            "2026-01-01 20:00:00", "first_reached_opposing_zone",
        )
        self.assertIs(selected, supply)

    def test_target_after_m15_return_inside_unclosed_h4_candle_is_ignored(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00", "origin_end": "2026-01-01 00:00:00",
        }
        supply = {
            "tf": "H1", "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2026-01-01 04:00:00", "origin_end": "2026-01-01 04:00:00",
            "origin_end_close": "2026-01-01 05:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        source_bars = {"H4": [
            {"time":"2026-01-01 00:00:00","low":100,"high":101},
            {"time":"2026-01-01 04:00:00","low":102,"high":103},
        ]}
        execution_bars = [
            {"time":"2026-01-01 05:00:00","low":102,"high":102.5},
            {"time":"2026-01-01 07:00:00","low":100.5,"high":101.2},
            {"time":"2026-01-01 08:00:00","low":103.2,"high":103.8},
        ]
        selected = _target_for(
            demand, [supply], execution_bars, source_bars,
            "2026-01-01 09:00:00", "first_reached_opposing_zone",
        )
        self.assertIsNone(selected)

    def test_target_touch_during_candidate_base_formation_is_ignored(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        supply = {
            "tf": "H1", "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2026-01-02 00:00:00", "origin_end": "2026-01-02 02:00:00",
            "origin_end_close": "2026-01-02 03:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        source_bars = {"H4": [
            {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
        ]}
        execution_bars = [
            {"time": "2026-01-02 02:15:00", "low": 103.2, "high": 103.8},
        ]
        selected = _target_for(
            demand, [supply], execution_bars, source_bars,
            "2026-01-03 10:00:00", "first_reached_opposing_zone",
        )
        self.assertIsNone(selected)

    def test_preexisting_opposing_zone_can_be_destination_if_touched_after_origin(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        prior_supply = {
            "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2025-12-31 00:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        source_bars = {"H4": [
            {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
        ]}
        execution_bars = [
            {"time": "2026-01-01 05:00:00", "low": 103.2, "high": 103.8},
        ]
        selected = _target_for(
            demand, [prior_supply], execution_bars, source_bars,
            "2026-01-01 10:00:00", "first_reached_opposing_zone",
        )
        self.assertIs(selected, prior_supply)

    def test_same_origin_target_with_checkpoint_boundary_drift_is_one_target(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        first = {
            "tf": "D1", "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2025-12-31 00:00:00",
            "origin_end_close": "2025-12-31 00:00:00",
            "status": "VISUAL_REVIEW_AGREED",
        }
        first["checkpoint"] = 2
        repeated = dict(first, checkpoint=3, low=102.8, high=104.2)
        source_bars = {"H4": [
            {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
        ]}
        execution_bars = [
            {"time": "2026-01-01 05:00:00", "low": 102.9, "high": 103.5},
        ]
        diagnostics = []
        selected = _target_for(
            demand, [first, repeated], execution_bars, source_bars,
            "2026-01-01 10:00:00", "first_reached_opposing_zone",
            diagnostics=diagnostics,
        )
        self.assertIsNotNone(selected)
        self.assertEqual(selected["low"], 103.0)
        self.assertEqual(selected["high"], 104.0)
        self.assertFalse(any(
            item.get("reason") == "ambiguous_same_candle_touches"
            for item in diagnostics
        ))

    def test_same_candle_touch_of_distinct_targets_is_ambiguous(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        first = {"tf":"H1","direction":"SUPPLY","low":102.0,"high":103.0,"origin_start":"2025-12-30 00:00:00","status":"VISUAL_REVIEW_AGREED"}
        second = {"tf":"H1","direction":"SUPPLY","low":104.0,"high":105.0,"origin_start":"2025-12-31 00:00:00","status":"VISUAL_REVIEW_AGREED"}
        source_bars = {"H4":[
            {"time":"2026-01-01 00:00:00","low":100,"high":101},
            {"time":"2026-01-01 04:00:00","low":102,"high":103}]}
        execution_bars = [{"time":"2026-01-01 05:00:00","low":102,"high":105}]
        diagnostics = []
        self.assertIsNone(_target_for(
            demand,[first,second],execution_bars,source_bars,
            "2026-01-01 10:00:00","first_reached_opposing_zone",
            diagnostics=diagnostics))
        self.assertTrue(any(
            item.get("reason") == "ambiguous_same_candle_touches"
            for item in diagnostics
        ))

    def test_target_touched_only_after_source_zone_return_is_ignored(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        supply = {
            "direction": "SUPPLY", "low": 108.0, "high": 109.0,
            "origin_start": "2026-01-01 04:00:00", "status": "VISUAL_REVIEW_AGREED",
        }
        source_bars = {"H4": [
            {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
            {"time": "2026-01-01 08:00:00", "low": 100.5, "high": 102},
        ]}
        execution_bars = [
            {"time": "2026-01-01 05:00:00", "low": 102, "high": 103},
            {"time": "2026-01-01 08:00:00", "low": 100.5, "high": 102},
            {"time": "2026-01-01 09:00:00", "low": 108, "high": 109},
        ]
        selected = _target_for(
            demand, [supply], execution_bars, source_bars,
            "2026-01-01 10:00:00", "first_reached_opposing_zone",
        )
        self.assertIsNone(selected)


    def test_target_touched_before_source_zone_origin_is_never_eligible(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        preexisting_supply = {
            "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2025-12-30 00:00:00",
            "status": "VISUAL_REVIEW_AGREED",
        }
        bars = [
            {"time": "2025-12-31 23:00:00", "low": 103.2, "high": 103.8},
            {"time": "2026-01-01 04:00:00", "low": 102.0, "high": 102.9},
            {"time": "2026-01-01 05:00:00", "low": 102.0, "high": 102.8},
        ]
        selected = _target_for(
            demand, [preexisting_supply], bars,
            {"H4": [{"time": "2026-01-01 00:00:00", "low": 100, "high": 101}]},
            "2026-01-01 10:00:00", "first_reached_opposing_zone",
        )
        self.assertIsNone(selected)

    def test_m15_safety_entry_cannot_use_confirmation_before_discovery(self):
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=[], checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            require_m15_for_all_setups=True,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertTrue(h4["m15_confirmation_before_checkpoint_research_only"]["confirmed"])
        self.assertFalse(h4["m15_confirmation"]["confirmed"])
        self.assertEqual(h4["evaluation"]["status"], "incomplete")
        self.assertEqual(h4["evaluation"]["reason"], "confirmation_missing")
        self.assertIsNone(h4["simulation"])

    def test_m15_safety_entry_and_fill_are_after_checkpoint_and_confirmation(self):
        future = [
            {"time": "2026-01-03 13:00:00", "open": 102.0, "high": 103.0, "low": 100.5, "close": 100.7},
            {"time": "2026-01-03 13:15:00", "open": 100.5, "high": 102.5, "low": 100.0, "close": 102.2},
            {"time": "2026-01-03 13:30:00", "open": 102.2, "high": 109.5, "low": 102.0, "close": 108.5},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=future, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            require_m15_for_all_setups=True,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertTrue(h4["m15_confirmation"]["confirmed"])
        self.assertGreaterEqual(h4["m15_confirmation"]["candle_time"], self.checkpoint)
        self.assertEqual(h4["m15_confirmation"]["candle_time"], "2026-01-03 13:15:00")
        self.assertEqual(h4["m15_confirmation"]["candle_close_time"], "2026-01-03 13:30:00")
        self.assertEqual(h4["evaluation"]["order_type"], "MARKET_BUY")
        self.assertEqual(h4["simulation"]["entry_time"], "2026-01-03 13:30:00")
        self.assertGreaterEqual(h4["simulation"]["entry_time"], self.checkpoint)

    def test_summary_calculates_max_drawdown_in_entry_chronology(self):
        outcomes = [
            {"evaluation": {"status": "eligible"}, "simulation": {
                "status": "LOSS", "entry_time": "2026-01-03 10:00:00",
                "exit_time": "2026-01-03 11:00:00", "net_r": -1.0}},
            {"evaluation": {"status": "eligible"}, "simulation": {
                "status": "WIN", "entry_time": "2026-01-01 10:00:00",
                "exit_time": "2026-01-01 11:00:00", "net_r": 2.0}},
            {"evaluation": {"status": "eligible"}, "simulation": {
                "status": "LOSS", "entry_time": "2026-01-02 10:00:00",
                "exit_time": "2026-01-02 11:00:00", "net_r": -1.0}},
        ]
        summary = summarize_replay_execution(outcomes)
        self.assertEqual(summary["performance"]["net_r"], 0.0)
        self.assertEqual(summary["performance"]["max_drawdown_r"], 2.0)

    def test_summary_keeps_empty_performance_metrics_undefined(self):
        summary = summarize_replay_execution([])
        self.assertEqual(summary["score_9_or_10"], 0)
        self.assertIsNone(summary["performance"]["win_rate_pct"])


    def test_stop_buffer_is_independent_of_cost_sensitivity_scenario(self):
        baseline = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0.16, stop_buffer_min=0.32,
            target_policy="first_reached_opposing_zone",
        )
        stress = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0.32, stop_buffer_min=0.32,
            target_policy="first_reached_opposing_zone",
        )
        baseline_h4 = next(row for row in baseline if row["timeframe"] == "H4")
        stress_h4 = next(row for row in stress if row["timeframe"] == "H4")
        self.assertEqual(baseline_h4["stop_buffer"], 0.32)
        self.assertEqual(stress_h4["stop_buffer"], 0.32)
        self.assertEqual(
            baseline_h4["evaluation"].get("stop"),
            stress_h4["evaluation"].get("stop"),
        )
        self.assertEqual(
            baseline_h4["evaluation"].get("risk_reward"),
            stress_h4["evaluation"].get("risk_reward"),
        )


    def test_future_m15_confirmation_is_used_only_after_discovery_checkpoint(self):
        closed_without_touch = dict(self.closed)
        closed_without_touch["M15"] = self.closed["M15"][:-2]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=closed_without_touch,
            future_m15_bars=self.m15, checkpoint_time="2026-01-03 12:00:00",
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertTrue(h4["m15_confirmation"]["confirmed"])
        self.assertTrue(h4["m15_confirmation_after_checkpoint_research_only"]["confirmed"])
        self.assertEqual(h4["m15_confirmation"]["candle_time"], "2026-01-03 12:15:00")
        self.assertFalse(h4["m15_confirmation_before_checkpoint_research_only"]["confirmed"])

    def test_score_9_uses_proximal_limit_not_historical_confirmation_close(self):
        checkpoint = "2026-01-03 13:00:00"
        bars = [
            {"time": "2026-01-01 04:00:00", "open": 101.0, "high": 102.0, "low": 101.0, "close": 101.5},
            {"time": "2026-01-02 01:00:00", "open": 107.0, "high": 109.0, "low": 107.0, "close": 108.0},
            {"time": "2026-01-03 12:00:00", "open": 101.5, "high": 102.0, "low": 100.5, "close": 100.7},
            # Bullish engulfing confirms at this candle's close (12:30), not its open.
            {"time": "2026-01-03 12:15:00", "open": 100.5, "high": 102.0, "low": 100.0, "close": 101.8},
            {"time": "2026-01-03 12:30:00", "open": 102.5, "high": 103.0, "low": 102.0, "close": 102.8},
            {"time": "2026-01-03 12:45:00", "open": 102.8, "high": 109.0, "low": 102.0, "close": 108.5},
        ]
        closed = dict(self.closed)
        closed["M15"] = bars[:4]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=closed,
            future_m15_bars=bars, checkpoint_time=checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertFalse(h4["m15_confirmation"]["confirmed"])
        self.assertTrue(h4["m15_confirmation_before_checkpoint_research_only"]["confirmed"])
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["entry"], 101.0)
        self.assertEqual(h4["evaluation"]["order_type"], "BUY_LIMIT")
        self.assertEqual(h4["simulation"]["status"], "NO_FORWARD_DATA")

    def test_unresolved_departure_candidate_is_not_a_standard_mode_target(self):
        source = [dict(self.records[0]), dict(self.records[1])]
        prior_target = dict(self.records[2])
        prior_target["checkpoint"] = 1
        prior_target["status"] = "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED"
        prior_target["review_departure"] = "diagonal"
        closed = dict(self.closed)
        closed["M15"] = self.closed["M15"] + [
            {"time": "2026-01-02 01:00:00", "low": 108.2, "high": 109.2},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=source, closed_bars_by_tf=closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            historical_candidate_records=[prior_target],
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertIsNone(h4["target_origin"])
        self.assertEqual(h4["evaluation"]["reason"], "prior_opposing_destination_missing")


    def test_target_diagnostics_explain_candidate_acceptance_and_rejections(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        candidates = [
            {"tf": "H1", "direction": "SUPPLY", "low": 103, "high": 104,
             "origin_start": "2025-12-31 00:00:00", "status": "REJECTED"},
            {"tf": "H1", "direction": "DEMAND", "low": 103, "high": 104,
             "origin_start": "2025-12-31 00:00:00", "status": "VISUAL_REVIEW_AGREED"},
            {"tf": "H1", "direction": "SUPPLY", "low": 103, "high": 104,
             "status": "VISUAL_REVIEW_AGREED"},
            {"tf": "H1", "direction": "SUPPLY", "low": 103, "high": 104,
             "origin_start": "2026-01-02 00:00:00", "status": "VISUAL_REVIEW_AGREED"},
            {"tf": "H1", "direction": "SUPPLY", "low": 100.5, "high": 101.5,
             "origin_start": "2025-12-31 00:00:00", "status": "VISUAL_REVIEW_AGREED"},
            {"tf": "H1", "direction": "SUPPLY", "low": 120, "high": 121,
             "origin_start": "2025-12-31 00:00:00", "status": "VISUAL_REVIEW_AGREED"},
            {"tf": "H1", "direction": "SUPPLY", "low": 103, "high": 104,
             "origin_start": "2025-12-31 00:00:00", "status": "VISUAL_REVIEW_AGREED"},
        ]
        execution_bars = [
            {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
            {"time": "2026-01-01 05:00:00", "low": 103.2, "high": 103.8},
        ]
        diagnostics = []
        selected = _target_for(
            demand, candidates, execution_bars,
            {"H4": [{"time": "2026-01-01 00:00:00", "low": 100, "high": 101}]},
            "2026-01-01 10:00:00", "first_reached_opposing_zone",
            diagnostics=diagnostics,
        )
        self.assertIs(selected, candidates[-1])
        reasons = [item.get("reason") for item in diagnostics]
        self.assertIn("status_not_accepted", reasons)
        self.assertIn("not_opposing_direction", reasons)
        self.assertIn("missing_origin_time", reasons)
        self.assertIn("created_after_checkpoint", reasons)
        self.assertIn("not_beyond_source_zone", reasons)
        self.assertIn("not_reached_before_source_return", reasons)
        accepted = next(item for item in diagnostics if item.get("event") == "candidate_accepted")
        self.assertEqual(accepted["reason"], "reached_before_source_return")
        self.assertEqual(accepted["first_reached_time"], "2026-01-01 04:00:00")
        self.assertTrue(any(item.get("event") == "target_selected" for item in diagnostics))

    def test_target_diagnostics_report_policy_and_source_departure_blockers(self):
        demand = {
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 00:00:00",
        }
        no_departure = [{"time": "2026-01-01 04:00:00", "low": 100.2, "high": 100.8}]
        diagnostics = []
        self.assertIsNone(_target_for(
            demand, [], no_departure,
            {"H4": [{"time": "2026-01-01 00:00:00", "low": 100, "high": 101}]},
            "2026-01-01 10:00:00",
            "first_reached_opposing_zone", diagnostics=diagnostics,
        ))
        self.assertEqual(diagnostics[-1]["reason"], "source_zone_not_departed")
        diagnostics = []
        self.assertIsNone(_target_for(
            demand, [], [], {}, "2026-01-01 10:00:00",
            "unresolved", diagnostics=diagnostics,
        ))
        self.assertEqual(diagnostics[0]["reason"], "target_policy_not_enabled")




    def test_target_search_parses_each_execution_timestamp_once(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from services import pdf_target_selection as module
        start = datetime(2026, 1, 1, 0, 0)
        execution_bars = []
        for index in range(6000):
            stamp = start + timedelta(minutes=15 * index)
            low, high = (100.2, 100.8) if index == 0 else (103.2, 103.8)
            execution_bars.append({
                "time": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                "low": low, "high": high,
            })
        candidates = [{
            "direction": "SUPPLY", "low": 103.0, "high": 104.0,
            "origin_start": "2025-12-31 00:00:00",
            "status": "VISUAL_REVIEW_AGREED",
        } for _ in range(51)]
        zone = {
            "tf": "M15", "direction": "DEMAND", "low": 100.0,
            "high": 101.0, "origin_start": "2026-01-01 00:00:00",
        }
        real_utc = module._utc
        with patch("services.pdf_target_selection._utc", wraps=real_utc) as utc_spy:
            selected = _target_for(
                zone, candidates, execution_bars, {},
                execution_bars[-1]["time"], "first_reached_opposing_zone",
            )
        self.assertIsNotNone(selected)
        self.assertLessEqual(
            utc_spy.call_count, len(execution_bars) + len(candidates) + 4,
            "each execution timestamp should be parsed once",
        )

    def test_score_9_default_false_preserves_proximal_limit_without_m15_confirmation(self):
        no_confirmation = dict(self.closed)
        no_confirmation["M15"] = self.closed["M15"][:-2]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=no_confirmation,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            require_m15_for_all_setups=False,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["order_type"], "BUY_LIMIT")
        self.assertFalse(h4["m15_confirmation"]["confirmed"])

    def test_score_9_opt_in_requires_closed_m15_confirmation(self):
        no_confirmation = dict(self.closed)
        no_confirmation["M15"] = self.closed["M15"][:-2]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=no_confirmation,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            require_m15_for_all_setups=True,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertEqual(h4["evaluation"]["status"], "incomplete")
        self.assertEqual(h4["evaluation"]["reason"], "confirmation_missing")
        self.assertIsNone(h4["simulation"])

    def test_score_9_opt_in_uses_m15_market_entry_and_rechecks_execution_rr(self):
        future = self.m15 + [
            {"time":"2026-01-03 13:00:00","open":102.0,"high":103.0,"low":100.5,"close":100.7},
            {"time":"2026-01-03 13:15:00","open":100.5,"high":102.5,"low":100.0,"close":102.2},
            {"time":"2026-01-03 13:30:00","open":102.2,"high":109.5,"low":102.0,"close":109.0},
        ]
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=future, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
            require_m15_for_all_setups=True,
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertEqual(h4["evaluation"]["order_type"], "MARKET_BUY")
        self.assertEqual(h4["evaluation"]["entry"], h4["m15_confirmation"]["confirmation_close"])
        self.assertGreaterEqual(h4["evaluation"]["m15_execution_risk_reward"], 2.0)
        self.assertEqual(h4["evaluation"]["entry_rule"], "first_valid_closed_m15_confirmation_close_next_candle")
        self.assertEqual(h4["simulation"]["status"], "WIN")

    def test_score_9_opt_in_rejects_m15_entry_when_execution_rr_below_1_2(self):
        from unittest.mock import patch
        forced_confirmation = {
            "confirmed": True, "direction": "BUY",
            "candle_time": "2026-01-03 13:15:00",
            "confirmation_close": 107.9,
        }
        with patch("backtest.pdf_replay_execution.find_first_m15_confirmation", return_value=forced_confirmation):
            outcomes = evaluate_replay_checkpoint(
                records=self.records, closed_bars_by_tf=self.closed,
                future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
                tick_size=0.01, cost_per_side=0,
                target_policy="first_reached_opposing_zone",
                require_m15_for_all_setups=True,
            )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "reject")
        self.assertEqual(h4["evaluation"]["reason"], "confirmation_entry_risk_reward_below_minimum_1_2")
        self.assertLess(h4["evaluation"]["m15_execution_risk_reward"], 2.0)
        self.assertIsNone(h4["simulation"])


if __name__ == "__main__":
    unittest.main()
