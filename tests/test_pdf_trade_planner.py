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

    def test_supply_stop_above_zone(self):
        z=dict(self.zone,direction="SUPPLY",low=110,high=111,planned_entry=109,planned_stop=111.5)
        opp={"direction":"DEMAND","low":102,"high":103}
        r=score_pdf_zone(z,opp)
        self.assertEqual(r["stop"],111.5)
        self.assertEqual(r["target"],103)

if __name__=="__main__": unittest.main()
