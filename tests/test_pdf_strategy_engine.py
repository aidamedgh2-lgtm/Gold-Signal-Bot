import unittest

from services.pdf_strategy_engine import evaluate_pdf_candidate


class PdfStrategyEngineTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "departure": "sharp", "origin_start": "2026-01-01 00:00:00",
            "planned_entry": 100.5, "planned_stop": 99.5,
        }
        self.review = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "confidence": 0.95,
            "evidence": "Clear single-candle origin and sharp departure",
        }
        self.bars = {
            "H4": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-01 04:00:00", "low": 102, "high": 103},
                {"time": "2026-01-01 08:00:00", "low": 102, "high": 103},
            ],
            "D1": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-02 00:00:00", "low": 102, "high": 103},
            ],
            "M15": [
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-01 00:15:00", "low": 102, "high": 103},
            ],
        }
        self.mtf = {"M15": [
            {"direction": "DEMAND", "low": 100.2, "high": 100.8,
             "departure": "sharp", "status": "VISUAL_REVIEW_AGREED"},
        ]}
        self.opposing = {"direction": "SUPPLY", "low": 107.0, "high": 108.0}

    def evaluate(self, **overrides):
        args = dict(
            zone=self.zone, visual_review=self.review, timeframe="H4",
            bars_by_timeframe=self.bars, candidates_by_timeframe=self.mtf,
            opposing_zone=self.opposing, tick_size=None,
        )
        args.update(overrides)
        return evaluate_pdf_candidate(**args)

    def test_visual_review_pipeline_scores_only_explicit_risk_levels(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["order_type"], "BUY_LIMIT")
        self.assertEqual(result["entry"], 100.5)
        self.assertEqual(result["stop"], 99.5)
        self.assertEqual(result["target"], 107.0)
        self.assertEqual(result["score"], 9)

    def test_visual_disagreement_fails_closed(self):
        review = dict(self.review, departure="diagonal")
        result = self.evaluate(visual_review=review)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["reason"], "visual_departure_disagreement")
        self.assertIsNone(result["score"])

    def test_missing_opposing_destination_fails_closed(self):
        result = self.evaluate(opposing_zone=None)
        self.assertEqual(result["reason"], "prior_opposing_destination_missing")

    def test_missing_entry_or_stop_fails_closed(self):
        zone = dict(self.zone, planned_entry=None)
        result = self.evaluate(zone=zone)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("planned_entry", result["unknown"])

    def test_sharp_parent_without_lower_match_scores_mtf_zero(self):
        result = self.evaluate(candidates_by_timeframe={})
        self.assertEqual(result["status"], "monitor")
        self.assertEqual(result["score"], 8)
        self.assertEqual(result["criteria"]["multi_timeframe"], 0)

    def test_diagonal_parent_needs_sharp_lower_timeframe(self):
        zone = dict(self.zone, departure="diagonal")
        review = dict(self.review, departure="diagonal")
        mtf = {"M15": [
            {"direction": "DEMAND", "low": 100.2, "high": 100.8,
             "departure": "diagonal", "status": "VISUAL_REVIEW_AGREED"}
        ]}
        result = self.evaluate(zone=zone, visual_review=review,
                               candidates_by_timeframe=mtf)
        self.assertEqual(result["reason"], "no_sharp_lower_timeframe_confirmation")

    def test_duration_disagreement_blocks_score(self):
        bars = dict(self.bars)
        bars["D1"] = [
            {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-02 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-03 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-04 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-05 00:00:00", "low": 100, "high": 101},
            {"time": "2026-01-06 00:00:00", "low": 100, "high": 101},
        ]
        result = self.evaluate(bars_by_timeframe=bars)
        self.assertEqual(result["reason"], "d1_h4_duration_disagreement_or_missing_bars")
        self.assertIsNone(result["score"])


if __name__ == "__main__":
    unittest.main()
