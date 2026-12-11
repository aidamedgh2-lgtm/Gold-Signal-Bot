import unittest
from strategy_fidelity import (
    approach_points, count_zone_visits, decision_for_score, departure_strength_points,
    duration_points, duration_points_by_timeframe, hierarchical_mtf_points,
    reward_risk_points, score_six_criteria, visit_points, trace_zone_visits,
    matching_lower_timeframes, timeframe_candle_close, zone_tolerance, compare_mtf_tolerance_variants,
)

def bar(low, high):
    return {"low": low, "high": high}

class FidelityTests(unittest.TestCase):
    def test_visual_unknowns_are_not_scored(self):
        self.assertIsNone(departure_strength_points(None))
        self.assertIsNone(departure_strength_points("uncertain"))
        self.assertIsNone(approach_points(None))
        self.assertIsNone(approach_points("uncertain"))
        self.assertEqual(departure_strength_points("sharp"), 2)
        self.assertEqual(departure_strength_points("diagonal"), 1)
        self.assertEqual(approach_points("fast"), 1)

    def test_rr_thresholds(self):
        self.assertEqual(reward_risk_points(10, 9, 13, "DEMAND"), (3.0, 2))
        self.assertEqual(reward_risk_points(10, 9, 12, "DEMAND"), (2.0, 1))
        self.assertEqual(reward_risk_points(10, 9, 11, "DEMAND"), (1.0, 0))

    def test_rr_supply_direction(self):
        self.assertEqual(reward_risk_points(10, 11, 7, "SUPPLY"), (3.0, 2))

    def test_mtf_hierarchy_two_and_three_frames(self):
        self.assertEqual(hierarchical_mtf_points(["MN1", "W1", "D1"]), 2)
        self.assertEqual(hierarchical_mtf_points(["W1", "D1", "H4"]), 2)
        self.assertEqual(hierarchical_mtf_points(["D1", "H4"]), 1)
        self.assertEqual(hierarchical_mtf_points(["MN1", "D1"]), 1)
        self.assertEqual(hierarchical_mtf_points(["H4", "H1"]), 1)
        self.assertEqual(hierarchical_mtf_points(["MN1", "D1", "H1"]), 2)

    def test_missing_parent_departure_is_not_assumed_sharp(self):
        parent = {"direction": "DEMAND", "low": 2300.0, "high": 2310.0}
        with self.assertRaises(ValueError):
            matching_lower_timeframes("H4", parent, {})

    def test_lower_timeframe_confirmation_requires_same_direction_and_overlap(self):
        parent = {"direction": "DEMAND", "low": 2300.0, "high": 2310.0, "departure": "sharp"}
        candidates = {
            "H1": [
                {"direction": "DEMAND", "low": 2305.0, "high": 2315.0, "departure": "sharp"},
            ],
            "M15": [
                {"direction": "DEMAND", "low": 2308.0, "high": 2312.0, "departure": "sharp"},
            ],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["aligned_timeframes"], ["H4", "H1", "M15"])
        self.assertEqual(result["points"], 2)

    def test_lower_timeframe_direction_or_zone_mismatch_does_not_confirm(self):
        parent = {"direction": "DEMAND", "low": 2300.0, "high": 2310.0, "departure": "sharp"}
        candidates = {
            "H1": [{"direction": "SUPPLY", "low": 2305.0, "high": 2308.0}],
            "M15": [{"direction": "DEMAND", "low": 2311.0, "high": 2315.0}],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["aligned_timeframes"], ["H4"])
        self.assertEqual(result["points"], 0)

    def test_diagonal_impulse_can_align_when_visual_zone_matches(self):
        parent = {"direction": "DEMAND", "low": 2300, "high": 2310, "departure": "diagonal"}
        diagonal_lower = {"H1": [{"direction": "DEMAND", "low": 2302, "high": 2308, "departure": "sharp"}]}
        result = matching_lower_timeframes("H4", parent, diagonal_lower)
        self.assertEqual(result["aligned_timeframes"], ["H4", "H1"])
        self.assertEqual(result["points"], 1)

    def test_diagonal_parent_is_not_confirmed_by_diagonal_lower_frame(self):
        parent = {"direction": "DEMAND", "low": 2300, "high": 2310, "departure": "diagonal"}
        candidates = {"H1": [{
            "direction": "DEMAND", "low": 2302, "high": 2308, "departure": "diagonal"
        }]}
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["aligned_timeframes"], ["H4"])
        self.assertEqual(result["points"], 0)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["rejection_reason"], "diagonal_parent_requires_sharp_lower_confirmation")

    def test_sideways_parent_is_hard_rejected(self):
        parent = {"direction": "DEMAND", "low": 2300, "high": 2310, "departure": "sideways"}
        result = matching_lower_timeframes("H4", parent, {
            "H1": [{"direction": "DEMAND", "low": 2302, "high": 2308, "departure": "sharp"}]
        })
        self.assertFalse(result["eligible"])
        self.assertEqual(result["rejection_reason"], "parent_departure_not_directional")

    def test_lower_timeframe_sideways_or_ai_disagreement_cannot_confirm(self):
        parent = {"direction": "DEMAND", "low": 2300, "high": 2310, "departure": "diagonal"}
        candidates = {"H1": [
            {"direction": "DEMAND", "low": 2302, "high": 2308, "departure": "sharp", "status": "REVIEW_DISAGREES"},
            {"direction": "DEMAND", "low": 2302, "high": 2308, "departure": "sideways", "status": "VISUAL_REVIEW_AGREED"},
        ]}
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["points"], 0)
        self.assertEqual(result["aligned_timeframes"], ["H4"])

    def test_two_timeframes_get_one_point_three_get_two(self):
        parent = {"direction": "SUPPLY", "low": 2400.0, "high": 2410.0, "departure": "sharp"}
        one_match = {"H1": [{"direction": "SUPPLY", "low": 2405.0, "high": 2415.0, "departure": "sharp"}]}
        two_matches = {
            **one_match,
            "M15": [{"direction": "SUPPLY", "low": 2402.0, "high": 2408.0, "departure": "sharp"}],
        }
        self.assertEqual(matching_lower_timeframes("H4", parent, one_match)["points"], 1)
        self.assertEqual(matching_lower_timeframes("H4", parent, two_matches)["points"], 2)


    def test_non_adjacent_three_timeframes_align_without_sequence_requirement(self):
        parent = {"direction": "DEMAND", "low": 2300.0, "high": 2310.0, "departure": "sharp"}
        candidates = {
            "MN1": [{"direction": "DEMAND", "low": 2302.0, "high": 2308.0, "departure": "diagonal"}],
            "D1": [{"direction": "DEMAND", "low": 2304.0, "high": 2312.0, "departure": "sharp"}],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(set(result["aligned_timeframes"]), {"MN1", "D1", "H4"})
        self.assertEqual(result["points"], 2)

    def test_alignment_requires_one_common_price_not_chain_overlap(self):
        parent = {"direction": "DEMAND", "low": 100.0, "high": 110.0, "departure": "sharp"}
        candidates = {
            "W1": [{"direction": "DEMAND", "low": 108.0, "high": 118.0, "departure": "sharp"}],
            "D1": [{"direction": "DEMAND", "low": 116.0, "high": 126.0, "departure": "sharp"}],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["points"], 1)
        self.assertEqual(len(result["aligned_timeframes"]), 2)

    def test_reference_candle_tolerance_min_and_mean_formulas(self):
        self.assertAlmostEqual(zone_tolerance(10.0, 20.0, 0.10, "min"), 1.0)
        self.assertAlmostEqual(zone_tolerance(10.0, 20.0, 0.10, "mean"), 1.5)

    def test_dynamic_tolerance_uses_final_base_candle_ranges(self):
        parent = {
            "direction": "DEMAND", "low": 2300.0, "high": 2310.0,
            "departure": "sharp", "reference_candle_range": 10.0,
        }
        candidates = {"MN1": [{
            "direction": "DEMAND", "low": 2311.2, "high": 2320.0,
            "departure": "sharp", "reference_candle_range": 20.0,
        }]}
        exact = matching_lower_timeframes("H4", parent, candidates)
        min_margin = matching_lower_timeframes(
            "H4", parent, candidates, tolerance_alpha=0.10, tolerance_method="min"
        )
        mean_margin = matching_lower_timeframes(
            "H4", parent, candidates, tolerance_alpha=0.10, tolerance_method="mean"
        )
        self.assertEqual(exact["points"], 0)
        self.assertEqual(min_margin["points"], 0)
        self.assertEqual(mean_margin["points"], 1)
        self.assertAlmostEqual(mean_margin["tolerance"], 1.5)

    def test_missing_reference_ranges_never_create_dynamic_margin(self):
        parent = {"direction": "SUPPLY", "low": 100.0, "high": 110.0, "departure": "sharp"}
        candidates = {"MN1": [{
            "direction": "SUPPLY", "low": 110.5, "high": 120.0, "departure": "sharp"
        }]}
        result = matching_lower_timeframes(
            "H4", parent, candidates, tolerance_alpha=0.15, tolerance_method="mean"
        )
        self.assertEqual(result["tolerance"], 0.0)
        self.assertEqual(result["points"], 0)

    def test_tolerance_sweep_compares_both_formulas_and_three_alpha_values(self):
        parent = {
            "direction": "DEMAND", "low": 100.0, "high": 110.0,
            "departure": "sharp", "reference_candle_range": 10.0,
        }
        candidates = {"MN1": [{
            "direction": "DEMAND", "low": 110.8, "high": 120.0,
            "departure": "sharp", "reference_candle_range": 20.0,
        }]}
        results = compare_mtf_tolerance_variants("H4", parent, candidates)
        self.assertEqual(len(results), 6)
        self.assertEqual({r["method"] for r in results}, {"min", "mean"})
        self.assertEqual({r["alpha"] for r in results}, {0.05, 0.10, 0.15})

    def test_alignment_tolerance_is_explicit_and_applied_to_zone_edges(self):
        parent = {"direction": "SUPPLY", "low": 2400.0, "high": 2410.0, "departure": "sharp"}
        candidates = {"MN1": [{"direction": "SUPPLY", "low": 2410.8, "high": 2420.0, "departure": "sharp"}]}
        exact = matching_lower_timeframes("H4", parent, candidates)
        tolerant = matching_lower_timeframes("H4", parent, candidates, tolerance=1.0)
        self.assertEqual(exact["points"], 0)
        self.assertEqual(tolerant["points"], 1)

    def test_contiguous_touches_are_one_visit(self):
        bars = [bar(20, 21), bar(9, 10), bar(9.5, 10.5), bar(20, 21),
                bar(9, 10), bar(20, 21), bar(9, 10)]
        self.assertEqual(count_zone_visits(bars, 9, 10, 0), 2)
        self.assertEqual(visit_points(0), 2)
        self.assertEqual(visit_points(1), 2)
        self.assertEqual(visit_points(2), 1)
        self.assertEqual(visit_points(3), 0)

    def test_original_departure_overlap_is_not_counted_as_a_return_visit(self):
        bars = [
            bar(9, 10),       # final base candle
            bar(9.5, 10.2),   # initial departure still overlaps the zone
            bar(9.8, 10.1),   # departure continuation still overlaps
            bar(10.2, 11),    # price has fully left the zone
            bar(9.5, 10.2),   # first actual return
            bar(10.2, 11),
            bar(9.6, 10.1),   # second actual return
        ]
        self.assertEqual(count_zone_visits(bars, 9, 10, 0), 2)


    def test_visits_require_post_base_departure_before_any_return(self):
        bars = [
            {"low": 9.0, "high": 10.0, "time": "base-close"},
            {"low": 9.5, "high": 10.2, "time": "launch-overlap-1"},
            {"low": 9.7, "high": 10.1, "time": "launch-overlap-2"},
            {"low": 10.2, "high": 11.0, "time": "first-clear-exit"},
            {"low": 9.6, "high": 10.1, "time": "first-real-return"},
            {"low": 10.3, "high": 11.0, "time": "leave-again"},
            {"low": 9.7, "high": 10.2, "time": "second-real-return"},
        ]
        trace = trace_zone_visits(bars, 9.0, 10.0, 0)
        self.assertTrue(trace["departure_confirmed"])
        self.assertEqual(trace["visit_count"], 2)
        self.assertEqual([item["time"] for item in trace["visits"]],
                         ["first-real-return", "second-real-return"])
        self.assertEqual(count_zone_visits(bars, 9.0, 10.0, 0), 2)

    def test_no_visit_if_price_never_closes_outside_after_base(self):
        bars = [
            {"low": 9.0, "high": 10.0},
            {"low": 9.2, "high": 10.1},
            {"low": 9.4, "high": 10.2},
            {"low": 9.1, "high": 9.9},
        ]
        trace = trace_zone_visits(bars, 9.0, 10.0, 0)
        self.assertFalse(trace["departure_confirmed"])
        self.assertEqual(trace["visit_count"], 0)

    def test_duration_counts_touches_not_base_length(self):
        bars = [bar(9, 10), bar(10, 11), bar(20, 21), bar(9.5, 10.5), bar(20, 21)]
        self.assertEqual(duration_points(bars, 9, 10), (1, 3))
        self.assertEqual(duration_points(bars * 2, 9, 10), (0, 6))

    def test_duration_requires_d1_h4_agreement(self):
        result = duration_points_by_timeframe([bar(9, 10)] * 3, [bar(9, 10)] * 5, 9, 10)
        self.assertIsNone(result["score"])
        self.assertEqual(result["d1_count"], 3)
        self.assertEqual(result["h4_count"], 5)

    def test_different_raw_counts_with_same_pdf_threshold_resolve(self):
        short = duration_points_by_timeframe([bar(9, 10)] * 1, [bar(9, 10)] * 4, 9, 10)
        long = duration_points_by_timeframe([bar(9, 10)] * 5, [bar(9, 10)] * 7, 9, 10)
        self.assertEqual(short["score"], 1)
        self.assertEqual(long["score"], 0)
        self.assertTrue(short["scores_agree"])
        self.assertTrue(long["scores_agree"])

    def test_total_withheld_until_all_criteria_verified(self):
        incomplete = score_six_criteria(
            departure_visual="uncertain", approach_visual=None,
            rr_points=2, mtf_points=2, visits=0, duration_points_value=1)
        self.assertFalse(incomplete["complete"])
        self.assertIsNone(incomplete["total"])
        complete = score_six_criteria(
            departure_visual="sharp", approach_visual="fast",
            rr_points=2, mtf_points=2, visits=0, duration_points_value=1)
        self.assertTrue(complete["complete"])
        self.assertEqual(complete["total"], 10)

    def test_timeframe_close_normalizes_timezone_to_utc(self):
        self.assertEqual(timeframe_candle_close("2026-01-01T10:00:00+02:00", "H1"), "2026-01-01 09:00:00")
        self.assertEqual(timeframe_candle_close("2026-01-01 10:00:00", "H1"), "2026-01-01 11:00:00")

    def test_pdf_decision_thresholds(self):
        self.assertEqual(decision_for_score(10), "pending_candidate")
        self.assertEqual(decision_for_score(9), "pending_candidate")
        self.assertEqual(decision_for_score(8), "monitor")
        self.assertEqual(decision_for_score(7), "monitor")
        self.assertEqual(decision_for_score(6), "reject")
        self.assertEqual(decision_for_score(None), "incomplete")


    def test_gemini_single_provider_accepted_zones_can_align_across_timeframes(self):
        parent = {
            "low": 100.0, "high": 102.0, "direction": "DEMAND",
            "departure": "sharp", "reference_candle_range": 2.0,
        }
        candidates = {
            "H1": [{
                "low": 100.5, "high": 101.5, "direction": "DEMAND",
                "departure": "sharp", "status": "GEMINI_SINGLE_PROVIDER_ACCEPTED",
                "reference_candle_range": 1.0,
            }],
            "M15": [{
                "low": 100.8, "high": 101.2, "direction": "DEMAND",
                "departure": "sharp", "status": "GEMINI_SINGLE_PROVIDER_ACCEPTED",
                "reference_candle_range": 0.5,
            }],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["aligned_timeframes"], ["H4", "H1", "M15"])
        self.assertEqual(result["points"], 2)

    def test_single_model_historical_zones_can_participate_in_mtf_matching(self):
        parent = {
            "low": 100.0, "high": 102.0, "direction": "DEMAND",
            "departure": "sharp", "reference_candle_range": 2.0,
        }
        candidates = {
            "H1": [{
                "low": 100.5, "high": 101.5, "direction": "DEMAND",
                "departure": "sharp", "status": "SINGLE_MODEL_HISTORICAL_ACCEPTED",
                "reference_candle_range": 1.0,
            }],
            "M15": [{
                "low": 100.8, "high": 101.2, "direction": "DEMAND",
                "departure": "sharp", "status": "SINGLE_MODEL_HISTORICAL_ACCEPTED",
                "reference_candle_range": 0.5,
            }],
        }
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["aligned_timeframes"], ["H4", "H1", "M15"])
        self.assertEqual(result["points"], 2)

    def test_agreed_unresolved_departure_zone_can_align_without_scoring_parent_departure(self):
        parent = {"direction": "DEMAND", "low": 100.0, "high": 110.0,
                  "departure": "sharp", "status": "VISUAL_REVIEW_AGREED"}
        candidates = {"H1": [{
            "direction": "DEMAND", "low": 104.0, "high": 108.0,
            "departure": "diagonal", "status": "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED",
        }]}
        result = matching_lower_timeframes("H4", parent, candidates)
        self.assertEqual(result["aligned_timeframes"], ["H4", "H1"])
        self.assertEqual(result["points"], 1)

    def test_visit_trace_reports_each_start_and_merged_touch_cluster(self):
        from strategy_fidelity import trace_zone_visits
        bars = [
            {"time": "2026-01-01T00:00:00Z", "low": 9, "high": 10},
            {"time": "2026-01-01T00:15:00Z", "low": 9.2, "high": 10.1},
            {"time": "2026-01-01T00:30:00Z", "low": 9.4, "high": 10.2},
            {"time": "2026-01-01T00:45:00Z", "low": 20, "high": 21},
            {"time": "2026-01-01T01:00:00Z", "low": 9, "high": 10},
            {"time": "2026-01-01T01:15:00Z", "low": 9.5, "high": 10.5},
            {"time": "2026-01-01T01:30:00Z", "low": 20, "high": 21},
            {"time": "2026-01-01T01:45:00Z", "low": 9, "high": 10},
        ]
        trace = trace_zone_visits(bars, 9, 10, 0)
        self.assertEqual(trace["visit_count"], 2)
        self.assertEqual([v["time"] for v in trace["visits"]],
                         ["2026-01-01T01:00:00Z", "2026-01-01T01:45:00Z"])
        self.assertEqual(len(trace["merged_touch_clusters"][0]), 2)

if __name__ == "__main__":
    unittest.main()
