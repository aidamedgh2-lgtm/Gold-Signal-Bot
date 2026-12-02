import unittest

from backtest.pdf_trade_simulator import simulate_pending_order, summarize_results


class PdfTradeSimulatorTests(unittest.TestCase):
    def setup(self, order="BUY_LIMIT"):
        if order == "BUY_LIMIT":
            return {"order_type": order, "entry": 100, "stop": 98, "target": 106,
                    "score": 9, "checkpoint_time": "2026-01-01T00:00:00Z"}
        return {"order_type": order, "entry": 100, "stop": 102, "target": 94,
                "score": 10, "checkpoint_time": "2026-01-01T00:00:00Z"}

    def test_buy_limit_win_with_explicit_cost(self):
        result = simulate_pending_order(setup=self.setup(), cost_per_side=0.1, bars=[
            {"time":"2026-01-01T01:00:00Z","open":102,"high":103,"low":99,"close":101},
            {"time":"2026-01-01T02:00:00Z","open":101,"high":107,"low":100,"close":106},
        ])
        self.assertEqual(result["status"], "WIN")
        self.assertLess(result["net_r"], result["gross_r"])

    def test_sell_limit_loss(self):
        result = simulate_pending_order(setup=self.setup("SELL_LIMIT"), cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":98,"high":101,"low":97,"close":100},
            {"time":"2026-01-01T02:00:00Z","open":100,"high":103,"low":99,"close":102},
        ])
        self.assertEqual(result["status"], "LOSS")

    def test_same_bar_stop_and_target_resolves_to_stop(self):
        result = simulate_pending_order(setup=self.setup(), cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":101,"high":107,"low":97,"close":104},
        ])
        self.assertEqual(result["status"], "LOSS")
        self.assertEqual(result["resolution"], "stop_first_conservative")

    def test_invalidated_before_entry_is_cancelled(self):
        result = simulate_pending_order(setup=self.setup(), cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":97,"high":99,"low":96,"close":98},
        ])
        self.assertEqual(result["status"], "CANCELLED_ZONE_INVALIDATED")

    def test_pending_order_not_filled(self):
        result = simulate_pending_order(setup=self.setup(), cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":103,"high":104,"low":102,"close":103},
        ])
        self.assertEqual(result["status"], "PENDING_UNFILLED")

    def test_market_entry_uses_confirmation_close_without_retest(self):
        setup = self.setup()
        setup["order_type"] = "MARKET_BUY"
        setup["entry"] = 100.5
        result = simulate_pending_order(setup=setup, cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":101,"high":107,"low":100,"close":106},
        ])
        self.assertEqual(result["status"], "WIN")
        self.assertEqual(result["entry"], 100.5)
        self.assertEqual(result["entry_time"], "2026-01-01T00:00:00Z")

    def test_market_gap_through_stop_uses_adverse_open_fill(self):
        setup = self.setup()
        setup["order_type"] = "MARKET_BUY"
        setup["entry"] = 100.5
        result = simulate_pending_order(setup=setup, cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":98.0,"high":99.0,"low":97.0,"close":98.5},
        ])
        self.assertEqual(result["status"], "LOSS")
        self.assertEqual(result["exit"], 98.0)
        self.assertEqual(result["gross_r"], -2.5)
        self.assertEqual(result["resolution"], "stop_gap_adverse_open")

    def test_rejects_score_below_pdf_threshold(self):
        setup = self.setup()
        setup["score"] = 8
        with self.assertRaises(ValueError):
            simulate_pending_order(setup=setup, cost_per_side=0, bars=[])

    def test_summary_does_not_fake_win_rate_without_closed_trades(self):
        result = summarize_results([{"status":"PENDING_UNFILLED"}])
        self.assertIsNone(result["win_rate_pct"])
        self.assertEqual(result["closed_trades"], 0)


if __name__ == "__main__":
    unittest.main()
