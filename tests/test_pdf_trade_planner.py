import unittest

from services.pdf_trade_planner import score_pdf_zone


class PdfTradePlannerTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "direction": "DEMAND",
            "low": 100.0,
            "high": 101.0,
            "departure_points": 2,
            "mtf_points": 2,
            "visit_points": 2,
            "visits": 1,
            "duration_d1": 2,
            "duration_h4": 4,
            "approach_points": 1,
            "tick_size": 0.01,
        }
        self.opposing = {"direction": "SUPPLY", "low": 107.0, "high": 108.0}

    def test_qualified_demand_uses_proximal_edge_and_opposing_zone(self):
        result = score_pdf_zone(self.zone, self.opposing)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["order_type"], "BUY_LIMIT")
        self.assertEqual(result["entry"], 101.0)
        self.assertEqual(result["stop"], 99.99)
        self.assertEqual(result["target"], 107.0)
        self.assertGreaterEqual(result["score"], 9)

    def test_unknown_criterion_blocks_final_score(self):
        zone = dict(self.zone)
        zone["approach_points"] = None
        result = score_pdf_zone(zone, self.opposing)
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["score"])

    def test_duration_disagreement_blocks_final_score(self):
        zone = dict(self.zone)
        zone["duration_d1"] = 3
        zone["duration_h4"] = 5
        result = score_pdf_zone(zone, self.opposing)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("duration_d1_h4_disagree", result["unknown"])

    def test_supply_uses_lower_proximal_edge(self):
        zone = dict(self.zone)
        zone.update({"direction": "SUPPLY", "low": 110.0, "high": 111.0})
        opposing = {"direction": "DEMAND", "low": 102.0, "high": 103.0}
        result = score_pdf_zone(zone, opposing)
        self.assertEqual(result["order_type"], "SELL_LIMIT")
        self.assertEqual(result["entry"], 110.0)
        self.assertEqual(result["stop"], 111.01)
        self.assertEqual(result["target"], 103.0)

    def test_target_on_wrong_side_rejects_setup(self):
        opposing = {"direction": "SUPPLY", "low": 100.5, "high": 101.0}
        result = score_pdf_zone(self.zone, opposing)
        self.assertEqual(result["status"], "ineligible")


if __name__ == "__main__":
    unittest.main()
