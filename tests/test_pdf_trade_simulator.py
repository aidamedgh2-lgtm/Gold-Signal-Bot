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
        setup["score"] = 8
        setup["entry"] = 100.5
        result = simulate_pending_order(setup=setup, cost_per_side=0, bars=[
            {"time":"2026-01-01T00:00:00Z","open":101,"high":107,"low":100,"close":106},
        ])
        self.assertEqual(result["status"], "WIN")
        self.assertEqual(result["entry"], 100.5)
        self.assertEqual(result["entry_time"], "2026-01-01T00:00:00Z")

    def test_market_gap_through_stop_uses_adverse_open_fill(self):
        setup = self.setup()
        setup["order_type"] = "MARKET_BUY"
        setup["score"] = 8
        setup["entry"] = 100.5
        result = simulate_pending_order(setup=setup, cost_per_side=0, bars=[
            {"time":"2026-01-01T01:00:00Z","open":97.0,"high":99.0,"low":96.0,"close":97.5},
        ])
        self.assertEqual(result["status"], "LOSS")
        self.assertEqual(result["exit"], 97.0)
        self.assertEqual(result["gross_r"], -1.4)
        self.assertEqual(result["resolution"], "stop_gap_adverse_open")

    def test_score_8_requires_market_confirmation_entry(self):
        setup = self.setup()
        setup["score"] = 8
        setup["order_type"] = "MARKET_BUY"
        result = simulate_pending_order(setup=setup, cost_per_side=0, bars=[
            {"time":"2026-01-01T00:15:00Z","open":100.5,"high":101,"low":100,"close":100.8},
        ])
        self.assertEqual(result["status"], "OPEN_AT_END")
        self.assertEqual(result["entry_time"], "2026-01-01T00:00:00Z")

    def test_score_8_cannot_use_pending_limit_order(self):
        setup = self.setup()
        setup["score"] = 8
        with self.assertRaisesRegex(ValueError, "scores 7-8 require"):
            simulate_pending_order(setup=setup, cost_per_side=0, bars=[])

    def test_score_9_cannot_use_market_confirmation_entry(self):
        setup = self.setup()
        setup["order_type"] = "MARKET_BUY"
        with self.assertRaisesRegex(ValueError, "scores 9-10 require"):
            simulate_pending_order(setup=setup, cost_per_side=0, bars=[])

    def test_summary_does_not_fake_win_rate_without_closed_trades(self):
        result = summarize_results([{"status":"PENDING_UNFILLED"}])
        self.assertIsNone(result["win_rate_pct"])
        self.assertEqual(result["closed_trades"], 0)


if __name__ == "__main__":
    unittest.main()


    def test_score_9_market_entry_requires_opt_in_and_matching_closed_m15_confirmation(self):
        setup = {
            "order_type": "MARKET_BUY", "entry": 101.2, "stop": 99.5,
            "target": 109.0, "score": 9, "checkpoint_time": "2026-01-03 12:30:00",
            "entry_rule": "first_valid_closed_m15_confirmation_close_next_candle",
            "require_m15_for_all_setups": True,
            "m15_confirmation": {
                "confirmed": True, "direction": "BUY", "confirmation_close": 101.2,
            },
        }
        bars = [
            {"time":"2026-01-03 12:30:00","open":101.2,"high":103.0,"low":100.4,"close":101.5},
            {"time":"2026-01-03 12:45:00","open":101.5,"high":109.5,"low":101.0,"close":109.0},
        ]
        result = simulate_pending_order(setup=setup, bars=bars, cost_per_side=0)
        self.assertEqual(result["status"], "WIN")
        invalid = dict(setup, require_m15_for_all_setups=False)
        with self.assertRaises(ValueError):
            simulate_pending_order(setup=invalid, bars=bars, cost_per_side=0)
