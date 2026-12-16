import unittest
from services.pdf_trade_planner import score_pdf_zone

class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.zone={"direction":"DEMAND","low":100.0,"high":101.0,"departure_points":2,
          "mtf_points":2,"visit_points":2,"visits":1,"duration_d1":2,"duration_h4":4,
          "approach_points":1,"planned_entry":100.5,"planned_stop":99.5}
        self.opposing={"direction":"SUPPLY","low":107.0,"high":108.0}

    def test_rr_and_six_criterion_score(self):
        r=score_pdf_zone(self.zone,self.opposing)
        self.assertEqual(r["status"],"eligible")
        self.assertEqual(r["risk_reward"],6.5)
        self.assertEqual(r["score"],10)

    def test_unknown_approach_preserves_rr_and_known_partial_score_without_full_score(self):
        z = dict(self.zone, approach_points=None)
        result = score_pdf_zone(z, self.opposing)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "approach_unresolved")
        self.assertIsNone(result["score"])
        self.assertEqual(result["partial_score"], 9)
        self.assertEqual(result["risk_reward"], 6.5)
        self.assertEqual(result["criteria"]["risk_reward"], 2)
        self.assertIsNone(result["criteria"]["approach"])
        self.assertEqual(result["unknown"], ["approach"])

    def test_entry_can_be_confirmation_close_outside_zone(self):
        z=dict(self.zone,planned_entry=102.0,planned_stop=99.5)
        r=score_pdf_zone(z,self.opposing)
        self.assertEqual(r["entry"],102.0)

    def test_rr_below_two_is_rejected_by_hard_gate(self):
        z=dict(self.zone,planned_entry=104.0,planned_stop=99.5)
        r=score_pdf_zone(z,self.opposing)
        self.assertAlmostEqual(r["risk_reward"], 2/3)
        self.assertEqual(r["reason"], "risk_reward_below_minimum_1_2")
        self.assertIsNone(r["score"])
        self.assertEqual(r["status"], "reject")

    def test_rr_two_gets_one_point(self):
        z=dict(self.zone,planned_entry=102.0,planned_stop=99.5)
        r=score_pdf_zone(z,self.opposing)
        self.assertEqual(r["risk_reward"],2.0)
        self.assertEqual(r["criteria"]["risk_reward"],1)

    def test_score_six_or_less_is_rejected(self):
        z=dict(self.zone,departure_points=2,mtf_points=0,visit_points=2,visits=1,
               duration_d1=5,duration_h4=5,approach_points=0)
        r=score_pdf_zone(z,self.opposing)
        self.assertEqual(r["score"],6)
        self.assertEqual(r["status"],"reject")

    def test_supply_stop_above_zone(self):
        z=dict(self.zone,direction="SUPPLY",low=110,high=111,planned_entry=109,planned_stop=111.5)
        opp={"direction":"DEMAND","low":102,"high":103}
        r=score_pdf_zone(z,opp)
        self.assertEqual(r["stop"],111.5)
        self.assertEqual(r["target"],103)

    def test_multiple_prior_impulse_zones_form_staged_targets(self):
        ladder = {
            "direction": "SUPPLY", "low": 107.0, "high": 108.0,
            "target_levels": [
                {"direction": "SUPPLY", "low": 102.0, "high": 102.5},
                {"direction": "SUPPLY", "low": 104.0, "high": 104.5},
                {"direction": "SUPPLY", "low": 107.0, "high": 108.0},
            ],
        }
        result = score_pdf_zone(self.zone, ladder)
        self.assertEqual(result["target_levels"], [102.0, 104.0, 107.0])
        self.assertEqual(result["target"], 107.0)
        self.assertEqual(result["risk_reward"], 6.5)
        self.assertEqual(result["target_management"]["target_1"], 102.0)
        self.assertEqual(result["target_management"]["target_2"], 104.0)
        self.assertEqual(result["target_management"]["target_3"], 107.0)
        self.assertTrue(result["target_management"]["move_stop_to_entry_after_target_1"])

    def test_target_ladder_uses_farthest_reached_destination_for_rr(self):
        ladder = {
            "direction": "SUPPLY", "low": 104.0, "high": 105.0,
            "target_levels": [
                {"direction": "SUPPLY", "low": 104.0, "high": 105.0},
                {"direction": "SUPPLY", "low": 107.0, "high": 108.0},
            ],
        }
        result = score_pdf_zone(self.zone, ladder)
        self.assertEqual(result["target"], 107.0)
        self.assertEqual(result["criteria"]["risk_reward"], 2)

if __name__=="__main__": unittest.main()
