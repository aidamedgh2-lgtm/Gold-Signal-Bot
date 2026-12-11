import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pdf_live_dry_run import (
    entry_ready,
    format_telegram_message,
    last_four_m15_start,
    load_live_state,
    notify_zone_once,
)
from services.m15_confirmation import evaluate_m15_confirmation


class PdfLiveDryRunTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "tf": "H1", "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "origin_start": "2026-01-01 09:00:00",
            "origin_end": "2026-01-01 09:00:00",
            "origin_end_close": "2026-01-01 10:00:00",
        }

    def test_confirmation_touch_is_limited_to_latest_four_closed_m15_bars(self):
        bars = [
            {"time": "2026-01-01 10:00:00", "open": 100.5, "high": 101.0, "low": 100.0, "close": 100.7},
            {"time": "2026-01-01 10:15:00", "open": 102.0, "high": 102.5, "low": 101.5, "close": 102.2},
            {"time": "2026-01-01 10:30:00", "open": 102.2, "high": 102.7, "low": 101.8, "close": 102.4},
            {"time": "2026-01-01 10:45:00", "open": 102.4, "high": 102.9, "low": 102.0, "close": 102.6},
            {"time": "2026-01-01 11:00:00", "open": 102.6, "high": 103.0, "low": 102.2, "close": 102.8},
        ]
        not_before = last_four_m15_start(bars)
        self.assertEqual(not_before, "2026-01-01 10:15:00")
        result = evaluate_m15_confirmation(bars, self.zone, not_before_time=not_before)
        self.assertFalse(result["confirmed"])
        self.assertEqual(result["reason"], "price_has_not_returned_to_zone")

    def test_score_seven_or_eight_requires_confirmation_and_actual_rr_two(self):
        result = {
            "status": "monitor", "score": 8, "order_type": "MARKET_BUY",
            "entry": 100.5, "stop": 99.5, "target": 103.0,
            "execution_risk_reward": 2.5,
        }
        confirmation = {"confirmed": True}
        self.assertTrue(entry_ready(result, confirmation))
        self.assertFalse(entry_ready(result, {"confirmed": False}))
        self.assertFalse(entry_ready(dict(result, execution_risk_reward=1.99), confirmation))

    def test_zone_state_prevents_duplicate_telegram_alert(self):
        result = {
            "status": "eligible", "score": 9, "order_type": "BUY_LIMIT",
            "entry": 101.0, "stop": 99.5, "target": 108.0, "timeframe": "H1",
            "zone": {"direction": "DEMAND", "low": 100.0, "high": 101.0},
            "target_management": {"target_1": 104.0, "target_2": 106.0, "target_3": 108.0},
        }
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "pdf_live_state.json"
            with (
                patch("pdf_live_dry_run.TELEGRAM_STATE_FILE", state_path),
                patch("pdf_live_dry_run.send_telegram_message") as send,
            ):
                state = load_live_state(state_path)
                self.assertTrue(notify_zone_once(self.zone, result, None, state, enabled=True))
                self.assertFalse(notify_zone_once(self.zone, result, None, state, enabled=True))
                self.assertEqual(send.call_count, 1)
                saved = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(next(iter(saved["zones"].values()))["status"], "limit_sent")

    def test_telegram_message_contains_required_trade_fields_and_targets(self):
        result = {
            "order_type": "MARKET_BUY", "timeframe": "H1", "score": 8,
            "entry": 100.5, "stop": 99.5, "target": 108.0,
            "execution_risk_reward": 2.5,
            "zone": {"direction": "DEMAND", "low": 100.0, "high": 101.0},
            "target_management": {"target_1": 104.0, "target_2": 106.0, "target_3": 108.0},
        }
        confirmation = {"confirmation_type": "BULLISH_REJECTION_WICK"}
        message = format_telegram_message(result, confirmation)
        for expected in (
            "MARKET_BUY", "H1", "100.0", "101.0", "8/10",
            "BULLISH_REJECTION_WICK", "100.5", "99.5",
            "TP1: 104.0", "TP2: 106.0", "TP3: 108.0",
        ):
            self.assertIn(expected, message)


    def test_monitor_notification_can_upgrade_once_to_confirmed_market_signal(self):
        monitor = {"status": "incomplete", "score": 8, "timeframe": "H1"}
        market = {
            "status": "monitor", "score": 8, "order_type": "MARKET_BUY",
            "entry": 100.5, "stop": 99.5, "target": 103.0,
            "execution_risk_reward": 2.5, "timeframe": "H1",
        }
        confirmation = {"confirmed": True, "confirmation_type": "BULLISH_REJECTION_WICK"}
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "pdf_live_state.json"
            with (
                patch("pdf_live_dry_run.TELEGRAM_STATE_FILE", state_path),
                patch("pdf_live_dry_run.send_telegram_message") as send,
            ):
                state = load_live_state(state_path)
                self.assertTrue(notify_zone_once(self.zone, monitor, None, state, enabled=True))
                self.assertTrue(notify_zone_once(self.zone, market, confirmation, state, enabled=True))
                self.assertEqual(send.call_count, 2)
                saved = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(next(iter(saved["zones"].values()))["status"], "market_sent")


if __name__ == "__main__":
    unittest.main()
