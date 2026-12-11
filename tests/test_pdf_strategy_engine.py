import unittest
from services.pdf_strategy_engine import evaluate_pdf_candidate

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.zone={"direction":"DEMAND","low":100.0,"high":101.0,"departure":"sharp","origin_start":"2026-01-01 00:00:00"}
        self.review={"departure":"sharp","approach":"fast","zone_readability":"clear","confidence":0.95,"evidence":"clear","review_independent":True,"zone_boundary_agreement":"agree"}
        self.bars={
          "H4":[{"time":"2026-01-01 00:00:00","low":100,"high":101},{"time":"2026-01-01 04:00:00","low":102,"high":103},{"time":"2026-01-01 08:00:00","low":102,"high":103}],
          "D1":[{"time":"2026-01-01 00:00:00","low":100,"high":101},{"time":"2026-01-02 00:00:00","low":102,"high":103}],
          "M15":[{"time":"2026-01-01 00:00:00","low":100,"high":101},{"time":"2026-01-01 00:15:00","low":102,"high":103}]}
        self.mtf={"M15":[{"direction":"DEMAND","low":100.2,"high":100.8,"departure":"sharp","status":"VISUAL_REVIEW_AGREED"}]}
        self.opp={"direction":"SUPPLY","low":107.0,"high":108.0}
        self.confirm={"confirmed":True,"confirmation_type":"BULLISH_REJECTION_WICK","confirmation_close":100.5,"candle_time":"2026-01-02 00:15:00","direction":"BUY"}

    def evaluate(self,**kw):
        args=dict(zone=self.zone,visual_review=self.review,timeframe="H4",bars_by_timeframe=self.bars,
          candidates_by_timeframe=self.mtf,opposing_zone=self.opp,tick_size=0.01,
          confirmation=self.confirm,stop_buffer=0.5)
        args.update(kw)
        return evaluate_pdf_candidate(**args)

    def test_score_9_uses_buy_limit_at_demand_proximal_edge_without_confirmation(self):
        r=self.evaluate(confirmation=None)
        self.assertEqual(r["entry"],101.0)
        self.assertEqual(r["stop"],99.5)
        self.assertEqual(r["score"],9)
        self.assertEqual(r["order_type"],"BUY_LIMIT")
        self.assertEqual(r["entry_rule"],"proximal_edge_pending_order")
        self.assertEqual(set(r["criteria"]),{"departure","risk_reward","multi_timeframe","visits","duration","approach"})

    def test_score_9_uses_sell_limit_at_supply_proximal_edge(self):
        supply=dict(self.zone,direction="SUPPLY",low=110.0,high=111.0)
        mtf={"M15":[{"direction":"SUPPLY","low":110.2,"high":110.8,
                     "departure":"sharp","status":"VISUAL_REVIEW_AGREED"}]}
        opposing={"direction":"DEMAND","low":102.0,"high":103.0}
        r=self.evaluate(zone=supply,candidates_by_timeframe=mtf,
                        opposing_zone=opposing,confirmation=None)
        self.assertEqual(r["status"],"eligible")
        self.assertEqual(r["entry"],110.0)
        self.assertEqual(r["stop"],111.5)
        self.assertEqual(r["order_type"],"SELL_LIMIT")
        self.assertEqual(r["entry_rule"],"proximal_edge_pending_order")

    def test_score_7_or_8_uses_confirmation_close_and_next_candle_entry(self):
        r=self.evaluate(candidates_by_timeframe={"M15":[]})
        self.assertEqual(r["status"],"monitor")
        self.assertEqual(r["entry"],100.5)
        self.assertEqual(r["order_type"],"MARKET_BUY")
        self.assertEqual(r["entry_rule"],"first_valid_closed_m15_confirmation_close_next_candle")
        self.assertGreaterEqual(r["execution_risk_reward"],2.0)

    def test_score_7_or_8_requires_confirmation(self):
        r=self.evaluate(candidates_by_timeframe={"M15":[]},confirmation=None)
        self.assertEqual(r["status"],"incomplete")
        self.assertEqual(r["reason"],"confirmation_missing")

    def test_score_7_or_8_rejects_confirmation_if_actual_rr_below_two(self):
        confirmation=dict(self.confirm,confirmation_close=106.0)
        r=self.evaluate(candidates_by_timeframe={"M15":[]},confirmation=confirmation)
        self.assertEqual(r["status"],"reject")
        self.assertEqual(r["reason"],"confirmation_entry_risk_reward_below_minimum_1_2")

    def test_multicandle_base_is_excluded_from_visits_and_duration(self):
        zone = dict(self.zone, origin_end="2026-01-01 06:00:00", origin_end_close="2026-01-01 07:00:00")
        timestamps = [f"2026-01-01 {hour:02d}:00:00" for hour in range(9)]
        bars = {
            "H4": [
                {"time": stamp, "low": 100.0, "high": 101.0}
                if hour <= 6 else {"time": stamp, "low": 102.0, "high": 103.0}
                for hour, stamp in enumerate(timestamps)
            ],
            "D1": [
                {"time": stamp, "low": 100.0, "high": 101.0}
                if hour <= 6 else {"time": stamp, "low": 102.0, "high": 103.0}
                for hour, stamp in enumerate(timestamps)
            ] + [
                {"time": f"2026-01-01 06:{minute:02d}:00", "low": 100.0, "high": 101.0}
                for minute in (10, 20, 30, 40, 50)
            ],
            "M15": self.bars["M15"],
        }
        result = self.evaluate(zone=zone, bars_by_timeframe=bars)
        self.assertEqual(result["visits"], 0)
        self.assertEqual(result["duration"]["d1_count"], 0)
        self.assertEqual(result["duration"]["h4_count"], 0)
        self.assertEqual(result["duration"]["score"], 1)

    def test_dynamic_mtf_margin_is_passed_through_to_matcher(self):
        zone = dict(self.zone, reference_candle_range=10.0)
        mtf = {"M15": [{
            "direction": "DEMAND", "low": 101.4, "high": 102.0,
            "departure": "sharp", "status": "VISUAL_REVIEW_AGREED",
            "reference_candle_range": 10.0,
        }]}
        exact = self.evaluate(zone=zone, candidates_by_timeframe=mtf)
        tolerant = self.evaluate(
            zone=zone, candidates_by_timeframe=mtf,
            mtf_tolerance_alpha=0.10, mtf_tolerance_method="mean",
        )
        self.assertEqual(exact["mtf"]["points"], 0)
        self.assertEqual(tolerant["mtf"]["points"], 1)
        self.assertAlmostEqual(tolerant["mtf"]["tolerance"], 1.0)

    def test_unresolved_visual_zone_boundaries_block_plan(self):
        review = dict(self.review, zone_boundary_agreement="uncertain")
        result = self.evaluate(visual_review=review)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "zone_boundary_unresolved")
        self.assertIn("zone_boundary_unresolved", result["blockers"])

    def test_missing_independent_visual_review_blocks_plan(self):
        review = dict(self.review, review_independent=False)
        result = self.evaluate(visual_review=review)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "independent_visual_review_missing")
        self.assertIn("independent_visual_review_missing", result["blockers"])

    def test_single_model_historical_review_can_use_primary_detector_evidence(self):
        review = dict(
            self.review,
            review_independent=False,
            review_status="SINGLE_MODEL_HISTORICAL_ACCEPTED",
            zone_boundary_agreement="single_model_only",
        )
        result = self.evaluate(visual_review=review, confirmation=None)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["score"], 9)
        self.assertEqual(result["order_type"], "BUY_LIMIT")

    def test_single_model_unknown_approach_keeps_rr_but_never_invents_score(self):
        review = dict(
            self.review,
            approach="uncertain",
            review_independent=False,
            review_status="SINGLE_MODEL_HISTORICAL_ACCEPTED",
            zone_boundary_agreement="single_model_only",
        )
        result = self.evaluate(visual_review=review, confirmation=self.confirm)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "approach_unresolved")
        self.assertIsNone(result["score"])
        self.assertAlmostEqual(result["risk_reward"], 4.0)
        self.assertIsNone(result["criteria"]["approach"])
        self.assertIn("approach_unresolved", result["blockers"])

    def test_score_9_does_not_require_m15_confirmation(self):
        r=self.evaluate(confirmation=None)
        self.assertEqual(r["status"],"eligible")
        self.assertEqual(r["order_type"],"BUY_LIMIT")

    def test_missing_buffer_blocks_plan(self):
        r=self.evaluate(stop_buffer=None)
        self.assertEqual(r["reason"],"positive_stop_buffer_missing")

    def test_wrong_direction_confirmation_blocks_monitor_entry(self):
        bad=dict(self.confirm, direction="SELL")
        r=self.evaluate(confirmation=bad,candidates_by_timeframe={"M15":[]})
        self.assertEqual(r["reason"], "confirmation_direction_mismatch")

    def test_reports_all_independent_blockers_without_relaxing_gate(self):
        uncertain = dict(self.review, approach="uncertain")
        result = self.evaluate(
            visual_review=uncertain, opposing_zone=None,
            confirmation=None, stop_buffer=None,
        )
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "approach_unresolved")
        self.assertEqual(
            set(result["blockers"]),
            {
                "approach_unresolved",
                "prior_opposing_destination_missing",
                "positive_stop_buffer_missing",
            },
        )
        self.assertEqual(result["primary_blocker"], "approach_unresolved")

if __name__=="__main__": unittest.main()
