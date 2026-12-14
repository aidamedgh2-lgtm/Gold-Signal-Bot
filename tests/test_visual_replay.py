import datetime as dt
import io
import urllib.error
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_path = Path(__file__).resolve().parents[1] / "backtest" / "visual_replay.py"
_spec = importlib.util.spec_from_file_location("visual_replay_under_test", _path)
visual_replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(visual_replay)
fetch = visual_replay.fetch


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.payload


class VisualReviewClassificationTests(unittest.TestCase):
    def test_provider_failure_is_not_counted_as_visual_disagreement(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp"},
            {"review_independent": False, "vision_provider": "unavailable",
             "departure": "uncertain", "zone_readability": "unclear"},
        )
        self.assertEqual(status, "REVIEW_UNAVAILABLE")

    def test_same_provider_assessment_is_never_accepted(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp", "detector_provider": "gemini",
             "detector_model": "gemini-3.5-flash-lite"},
            {"review_independent": False, "vision_provider": "gemini",
             "vision_model": "gemini-3.5-flash-lite", "departure": "sharp",
             "zone_readability": "clear", "zone_boundary_agreement": "agree"},
        )
        self.assertEqual(status, "REVIEW_UNAVAILABLE")

    def test_same_provider_disagreement_is_unavailable_not_a_second_opinion(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp", "detector_provider": "gemini",
             "detector_model": "gemini-3.5-flash-lite"},
            {"review_independent": False, "vision_provider": "gemini",
             "vision_model": "gemini-3.5-flash-lite", "departure": "diagonal",
             "zone_readability": "clear", "zone_boundary_agreement": "agree"},
        )
        self.assertEqual(status, "REVIEW_UNAVAILABLE")

    def test_successful_independent_disagreement_is_counted(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp", "detector_provider": "gemini"},
            {"review_independent": True, "vision_provider": "openrouter",
             "departure": "diagonal", "zone_readability": "clear",
             "zone_boundary_agreement": "agree"},
        )
        self.assertEqual(status, "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED")

    def test_sharp_diagonal_disagreement_keeps_clear_agreed_zone_but_not_departure_score(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp", "detector_provider": "gemini",
             "direction": "DEMAND"},
            {"review_independent": True, "vision_provider": "groq",
             "departure": "diagonal", "zone_readability": "clear",
             "zone_boundary_agreement": "agree"},
        )
        self.assertEqual(status, "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED")

    def test_sideways_or_uncertain_departure_is_not_accepted_as_directional_zone(self):
        for departure in ("sideways", "uncertain"):
            with self.subTest(departure=departure):
                status = visual_replay.classify_visual_review(
                    {"departure": "sharp", "detector_provider": "gemini"},
                    {"review_independent": True, "vision_provider": "groq",
                     "departure": departure, "zone_readability": "clear",
                     "zone_boundary_agreement": "agree"},
                )
                self.assertEqual(status, "REVIEW_DISAGREES")

    def test_only_complete_independent_agreement_is_approved(self):
        status = visual_replay.classify_visual_review(
            {"departure": "sharp", "detector_provider": "gemini"},
            {"review_independent": True, "vision_provider": "openrouter",
             "departure": "sharp", "zone_readability": "clear",
             "zone_boundary_agreement": "agree"},
        )
        self.assertEqual(status, "VISUAL_REVIEW_AGREED")


class CaseDiagnosticsTests(unittest.TestCase):
    def test_case_diagnostics_preserve_unknowns_and_explain_blockers(self):
        report = visual_replay.build_case_diagnostics([{
            "status": "VISUAL_REVIEW_AGREED",
            "case_id": "cp01_H4_DEMAND_example",
            "checkpoint": 1, "time_utc": "2026-12-01T00:00:00+00:00",
            "tf": "H4", "direction": "DEMAND", "low": 100.0, "high": 102.0,
            "review_provider": "openrouter", "review_model": "google/gemma-3-27b-it:free",
            "review_independent": True, "review_departure": "sharp",
            "approach": "uncertain", "readability": "clear",
            "zone_boundary_agreement": "agree", "review_confidence": 0.9,
            "partial_criteria": {"departure": 2, "risk_reward": None},
            "evaluation_reason": "approach_unresolved",
            "evaluation_blockers": ["approach_unresolved", "confirmation_missing"],
            "chart_path": "charts/example.png",
        }, {"status": "NO_CLEAR_ZONE"}])
        self.assertEqual(report["case_count"], 1)
        case = report["cases"][0]
        self.assertEqual(case["score"], None)
        self.assertEqual(case["criteria"]["risk_reward"], None)
        self.assertTrue(case["visual_review"]["independent"])
        self.assertEqual(len(case["blocker_explanations"]), 2)
        self.assertEqual(case["chart_path"], "charts/example.png")


class HistoricalTargetCoverageTests(unittest.TestCase):
    def test_historical_candidates_are_deduplicated_and_never_include_future_checkpoints(self):
        earlier = {
            "checkpoint": 2, "tf": "H1", "direction": "SUPPLY",
            "origin_start": "2026-01-02 00:00:00", "low": 105.0, "high": 106.0,
            "status": "VISUAL_REVIEW_AGREED",
        }
        duplicate = dict(earlier, checkpoint=3, low=104.9, high=106.1)
        future = dict(earlier, checkpoint=5, origin_start="2026-01-04 00:00:00")
        rejected = dict(earlier, checkpoint=1, status="REVIEW_DISAGREES")
        selected = visual_replay.historical_candidates_for_checkpoint(
            [earlier, duplicate, future, rejected], 3
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["checkpoint"], 2)
        self.assertEqual(selected[0]["low"], 104.9)
        self.assertEqual(selected[0]["high"], 106.1)


class ReplayEvidenceAttachmentTests(unittest.TestCase):
    def test_full_execution_score_is_attached_to_matching_replay_record(self):
        records = [{
            "checkpoint": 2, "tf": "H4", "origin_start": "2026-01-01 00:00:00",
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "final_score_complete": False, "final_score_total": None,
        }]
        outcomes = [{
            "checkpoint": 2, "timeframe": "H4", "origin_start": "2026-01-01 00:00:00",
            "direction": "DEMAND", "zone_low": 100.0, "zone_high": 101.0,
            "evaluation": {
                "status": "monitor", "score": 7,
                "criteria": {"departure": 2, "risk_reward": 1, "multi_timeframe": 1,
                             "visits": 1, "duration": 1, "approach": 1},
            },
            "m15_confirmation": {"confirmed": True},
        }]
        result = visual_replay.attach_execution_evidence(records, outcomes)
        self.assertTrue(result[0]["final_score_complete"])
        self.assertEqual(result[0]["final_score_total"], 7)
        self.assertEqual(result[0]["rr_points"], 1)
        self.assertEqual(result[0]["evaluation_status"], "monitor")
        self.assertTrue(result[0]["m15_confirmation"]["confirmed"])

    def test_execution_evidence_does_not_cross_match_other_checkpoint(self):
        records = [{
            "checkpoint": 1, "tf": "H4", "origin_start": "2026-01-01 00:00:00",
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
        }]
        outcomes = [{
            "checkpoint": 2, "timeframe": "H4", "origin_start": "2026-01-01 00:00:00",
            "direction": "DEMAND", "zone_low": 100.0, "zone_high": 101.0,
            "evaluation": {"status": "eligible", "score": 9, "criteria": {}},
        }]
        result = visual_replay.attach_execution_evidence(records, outcomes)
        self.assertNotIn("final_score_total", result[0])


class VisualReplayFetchTests(unittest.TestCase):
    def setUp(self):
        # Keep mocked network tests isolated from persistent market-data snapshots.
        self._cache_tmp = tempfile.TemporaryDirectory()
        self._original_cache_dir = os.environ.get("HISTORICAL_DATA_CACHE_DIR")
        os.environ["HISTORICAL_DATA_CACHE_DIR"] = self._cache_tmp.name
        self._original_api_key = visual_replay.KEY
        visual_replay.KEY = "test-api-key"

    def tearDown(self):
        visual_replay.KEY = self._original_api_key
        if self._original_cache_dir is None:
            os.environ.pop("HISTORICAL_DATA_CACHE_DIR", None)
        else:
            os.environ["HISTORICAL_DATA_CACHE_DIR"] = self._original_cache_dir
        self._cache_tmp.cleanup()

    def _values(self, now, invalid=False):
        delta = dt.timedelta(minutes=15)
        first = now - dt.timedelta(days=2) + delta
        values = []
        for i in range(20):
            stamp = first + i * delta
            values.append({"datetime": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": "10", "high": "8" if invalid else "12",
                "low": "9", "close": "11"})
        values.extend([
            {"datetime": "2026-11-28 10:30:00", "open": "10", "high": "12", "low": "9", "close": "11"},
            {"datetime": "2026-11-28 10:15:00", "open": "10", "high": "12", "low": "9", "close": "11"},
            {"datetime": "2026-11-28 10:00:00", "open": "10", "high": "12", "low": "9", "close": "11"},
        ])
        return values

    def test_keeps_latest_closed_candle_without_double_dropping(self):
        now = dt.datetime(2026, 11, 28, 10, 40, tzinfo=dt.timezone.utc)
        with patch.object(visual_replay.urllib.request, "urlopen", return_value=FakeResponse({"values": self._values(now)})):
            bars = fetch("15min", dt.timedelta(minutes=15), 2, now)
        times = [bar["time"] for bar in bars]
        self.assertIn("2026-11-28 10:15:00", times)
        self.assertNotIn("2026-11-28 10:30:00", times)

    def test_fixed_replay_end_date_resolves_to_next_utc_midnight(self):
        self.assertEqual(
            visual_replay.parse_replay_end_date("2026-12-07"),
            dt.datetime(2026, 12, 8, 0, 0, tzinfo=dt.timezone.utc),
        )

    def test_empty_replay_end_date_keeps_automatic_mode(self):
        self.assertIsNone(visual_replay.parse_replay_end_date(""))

    def test_required_empty_replay_end_date_fails_closed(self):
        with self.assertRaisesRegex(SystemExit, "REPLAY_END_DATE is required"):
            visual_replay.parse_replay_end_date("", required=True)

    def test_invalid_replay_end_date_is_rejected(self):
        for value in ("2026-2-07", "2026-02-30", "yesterday"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(SystemExit, "YYYY-MM-DD"):
                    visual_replay.parse_replay_end_date(value)

    def test_parses_date_only_daily_candle_timestamp(self):
        stamp = visual_replay.parse_utc("2026-11-27")
        self.assertEqual(stamp, dt.datetime(2026, 11, 27, tzinfo=dt.timezone.utc))

    def test_checkpoints_begin_after_all_timeframes_have_20_candles(self):
        histories = {}
        base = dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc)
        for interval, label, delta in visual_replay.TFS:
            count = int(dt.timedelta(days=900) / delta) + 30
            histories[label] = [
                {"time": (base + delta * i).strftime("%Y-%m-%d %H:%M:%S")}
                for i in range(count)
            ]
        checkpoints = visual_replay.build_checkpoints(histories, 3)
        first = checkpoints[0]
        for _, label, _delta in visual_replay.TFS:
            available = [
                bar for bar in histories[label]
                if visual_replay.parse_utc(bar["time"]) <= first
            ]
            self.assertGreaterEqual(len(available), 20)

    def test_checkpoints_fail_when_timeframes_do_not_overlap_after_warmup(self):
        histories = {}
        base = dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc)
        for _interval, label, delta in visual_replay.TFS:
            histories[label] = [
                {"time": (base + delta * i).strftime("%Y-%m-%d %H:%M:%S")}
                for i in range(20)
            ]
        with self.assertRaisesRegex(RuntimeError, "Insufficient overlapping"):
            visual_replay.build_checkpoints(histories, 2)

    def test_rejects_invalid_ohlc_order(self):
        now = dt.datetime(2026, 11, 28, 10, 40, tzinfo=dt.timezone.utc)
        with patch.object(visual_replay.urllib.request, "urlopen", return_value=FakeResponse({"values": self._values(now, invalid=True)})):
            with self.assertRaisesRegex(RuntimeError, "invalid OHLC ordering"):
                fetch("15min", dt.timedelta(minutes=15), 2, now)

    def test_retries_twelve_data_http_429(self):
        now = dt.datetime(2026, 11, 28, 10, 40, tzinfo=dt.timezone.utc)
        limited = urllib.error.HTTPError(
            "https://api.twelvedata.com/time_series", 429, "Too Many Requests",
            {"Retry-After": "0"}, io.BytesIO(b'{"message":"rate limited"}'),
        )
        with patch.object(
            visual_replay.urllib.request, "urlopen",
            side_effect=[limited, FakeResponse({"values": self._values(now)})],
        ) as mocked, patch.object(visual_replay.time, "sleep") as sleeper:
            bars = fetch("15min", dt.timedelta(minutes=15), 2, now)
        self.assertGreaterEqual(len(bars), 20)
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(5.0)

    def test_no_lookahead_for_daily_candle(self):
        bar = {"time": "2026-11-27"}
        self.assertEqual(
            visual_replay.candle_close_time(bar, "1day"),
            dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc),
        )

    def test_paginates_to_cover_full_requested_history(self):
        now = dt.datetime(2026, 11, 28, 10, 40, tzinfo=dt.timezone.utc)
        start = now - dt.timedelta(days=2)
        all_values = []
        for i in range(20):
            stamp = start + dt.timedelta(minutes=15 * i)
            all_values.append({
                "datetime": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": "10", "high": "12", "low": "9", "close": "11",
            })
        newest = list(reversed(all_values[10:]))
        oldest = list(reversed(all_values[:10]))
        with patch.object(
            visual_replay.urllib.request, "urlopen",
            side_effect=[
                FakeResponse({"values": newest}),
                FakeResponse({"values": oldest}),
            ],
        ) as mocked, patch.object(visual_replay.time, "sleep"):
            bars = fetch("15min", dt.timedelta(minutes=15), 2, now, outputsize=10)
        self.assertEqual(len(bars), 20)
        self.assertEqual(mocked.call_count, 2)


if __name__ == "__main__":
    unittest.main()
