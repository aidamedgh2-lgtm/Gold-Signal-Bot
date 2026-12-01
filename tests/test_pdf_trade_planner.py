import unittest

from services.pdf_trade_planner import score_pdf_zone


class PdfTradePlannerTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "departure_points": 2, "mtf_points": 2, "visit_points": 2,
            "visits": 1, "duration_d1": 2, "duration_h4": 4,
            "approach_points": 1, "planned_entry": 100.5, "planned_stop": 99.5,
        }
        self.opposing = {"direction": "SUPPLY", "low": 107.0, "high": 108.0}

    def test_score_uses_only_explicit_entry_stop_and_opposing_zone(self):
        result = score_pdf_zone(self.zone, self.opposing)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["entry"], 100.5)
        self.assertEqual(result["stop"], 99.5)
        self.assertEqual(result["target"], 107.0)
        self.assertEqual(result["risk_reward"], 6.5)
        self.assertGreaterEqual(result["score"], 9)

    def test_missing_entry_or_stop_blocks_score(self):
        for key in ("planned_entry", "planned_stop"):
            zone = dict(self.zone)
            zone[key] = None
            result = score_pdf_zone(zone, self.opposing)
            self.assertEqual(result["status"], "incomplete")
            self.assertIn(key, result["unknown"])
            self.assertIsNone(result["score"])

    def test_unknown_criterion_blocks_final_score(self):
        zone = dict(self.zone, approach_points=None)
        result = score_pdf_zone(zone, self.opposing)
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["score"])

    def test_duration_disagreement_blocks_final_score(self):
        zone = dict(self.zone, duration_d1=3, duration_h4=5)
        result = score_pdf_zone(zone, self.opposing)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("duration_d1_h4_disagree", result["unknown"])

    def test_supply_requires_stop_above_zone_and_uses_explicit_levels(self):
        zone = dict(self.zone, direction="SUPPLY", low=110.0, high=111.0,
                    planned_entry=110.5, planned_stop=111.5)
        opposing = {"direction": "DEMAND", "low": 102.0, "high": 103.0}
        result = score_pdf_zone(zone, opposing)
        self.assertEqual(result["order_type"], "SELL_LIMIT")
        self.assertEqual(result["entry"], 110.5)
        self.assertEqual(result["stop"], 111.5)
        self.assertEqual(result["target"], 103.0)

    def test_invalid_entry_or_stop_is_rejected(self):
        for updates in ({"planned_entry": 99.0}, {"planned_stop": 100.5}):
            zone = dict(self.zone, **updates)
            with self.subTest(updates=updates):
                with self.assertRaises(ValueError):
                    score_pdf_zone(zone, self.opposing)

    def test_target_on_wrong_side_rejects_setup(self):
        opposing = {"direction": "SUPPLY", "low": 100.25, "high": 101.0}
        result = score_pdf_zone(self.zone, opposing)
        self.assertEqual(result["status"], "ineligible")


if __name__ == "__main__":
    unittest.main()
