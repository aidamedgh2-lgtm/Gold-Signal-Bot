import unittest

from backtest.pdf_replay_execution import (
    evaluate_replay_checkpoint, summarize_replay_execution,
)


class PdfReplayExecutionTests(unittest.TestCase):
    def setUp(self):
        self.checkpoint = "2026-01-04 00:00:00"
        self.records = [
            {
                "tf": "H4", "status": "TWO_AI_AGREE", "direction": "DEMAND",
                "low": 100.0, "high": 101.0, "origin_start": "2026-01-01 00:00:00",
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "",
            },
            {
                "tf": "M15", "status": "TWO_AI_AGREE", "direction": "DEMAND",
                "low": 100.2, "high": 100.8, "origin_start": "2026-01-01 01:00:00",
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "",
            },
            {
                "tf": "H1", "status": "TWO_AI_AGREE", "direction": "SUPPLY",
                "low": 108.0, "high": 109.0, "origin_start": "2026-01-02 00:00:00",
                "detector_departure": "sharp", "review_departure": "sharp",
                "approach": "fast", "readability": "clear",
                "review_confidence": 0.95, "review_evidence": "clear",
                "unknown_reason": "",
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
                {"time": "2026-01-01 00:00:00", "low": 100, "high": 101},
                {"time": "2026-01-01 00:15:00", "low": 102, "high": 103},
            ],
            "H1": [
                {"time": "2026-01-02 00:00:00", "low": 108, "high": 109},
            ],
        }
        self.m15 = [
            {"time": "2026-01-02 01:00:00", "open": 107, "high": 108.5, "low": 107.5, "close": 108},
            {"time": "2026-01-03 12:00:00", "open": 102, "high": 103, "low": 100.5, "close": 102},
            {"time": "2026-01-03 12:15:00", "open": 102, "high": 109, "low": 100.5, "close": 108},
        ]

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
        outcomes = evaluate_replay_checkpoint(
            records=self.records, closed_bars_by_tf=self.closed,
            future_m15_bars=self.m15, checkpoint_time=self.checkpoint,
            tick_size=0.01, cost_per_side=0,
            target_policy="first_reached_opposing_zone",
        )
        h4 = next(row for row in outcomes if row["timeframe"] == "H4")
        self.assertEqual(h4["evaluation"]["status"], "eligible")
        self.assertEqual(h4["evaluation"]["score"], 9)
        self.assertEqual(h4["simulation"]["status"], "WIN")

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

    def test_summary_keeps_empty_performance_metrics_undefined(self):
        summary = summarize_replay_execution([])
        self.assertEqual(summary["score_9_or_10"], 0)
        self.assertIsNone(summary["performance"]["win_rate_pct"])


if __name__ == "__main__":
    unittest.main()
