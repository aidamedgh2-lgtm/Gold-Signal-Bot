import os
import unittest
from unittest.mock import patch

from backtest import visual_replay


class IndependentReplayReviewTests(unittest.TestCase):
    def setUp(self):
        self.zone = {
            "direction": "DEMAND", "low": 1.0, "high": 2.0,
            "departure": "sharp", "detector_provider": "gemini",
            "detector_model": "gemini-3.5-flash-lite",
        }
        self.bars = [{"time": "2026-01-01 00:00:00", "open": 1.0,
                      "high": 2.0, "low": 0.5, "close": 1.5}]

    @patch("backtest.visual_replay.assess_candidate_second_pass")
    def test_replay_routes_to_second_pass_and_passes_groq_and_openrouter_fallback(self, mocked):
        mocked.return_value = {"vision_provider": "groq", "vision_model": "qwen/qwen3.8-27b",
                               "review_independent": True}
        with patch.multiple(
            visual_replay, AI="gemini-key", MODEL="gemini-vision",
            GROQ_AI="groq-key", OPENROUTER_AI="openrouter-key",
            OPENROUTER_REVIEW_MODEL="google/gemma-3-27b-it:free",
            GEMINI_LAST_RESORT_MODEL="gemini-3.5-flash",
        ):
            result = visual_replay.review_candidate_independently(self.bars, self.zone)
        self.assertTrue(result["review_independent"])
        kwargs = mocked.call_args.kwargs
        self.assertEqual(kwargs["groq_api_key"], "groq-key")
        self.assertEqual(kwargs["openrouter_api_key"], "openrouter-key")
        self.assertEqual(kwargs["openrouter_model"], "google/gemma-3-27b-it:free")
        self.assertEqual(kwargs["gemini_review_model"], "gemini-3.5-flash")

    def test_independent_review_defaults_to_true(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(visual_replay.parse_require_independent_review())

    def test_single_model_mode_is_allowed_only_for_historical_runs(self):
        with patch.dict(os.environ, {
            "REQUIRE_INDEPENDENT_REVIEW": "false",
            "REPLAY_RUN_MODE": "historical",
        }, clear=True):
            self.assertFalse(visual_replay.parse_require_independent_review())
        with patch.dict(os.environ, {
            "REQUIRE_INDEPENDENT_REVIEW": "false",
            "REPLAY_RUN_MODE": "smoke",
        }, clear=True):
            with self.assertRaises(SystemExit):
                visual_replay.parse_require_independent_review()

    @patch("backtest.visual_replay.review_candidate_independently")
    def test_single_model_mode_skips_second_pass_and_uses_detector_only(self, second_pass):
        candidate = dict(
            self.zone,
            boundary_status="clear",
            confidence=0.91,
            evidence="Visible sharp departure from the complete demand base",
            approach="fast",
            approach_evidence="Completed steep return into the source zone",
        )
        result = visual_replay.review_candidate_for_mode(
            self.bars, candidate, require_independent_review=False
        )
        second_pass.assert_not_called()
        self.assertEqual(result["review_status"], "SINGLE_MODEL_HISTORICAL_ACCEPTED")
        self.assertFalse(result["review_independent"])
        self.assertEqual(result["departure"], "sharp")
        self.assertEqual(result["approach"], "fast")
        self.assertEqual(result["zone_boundary_agreement"], "single_model_only")
        self.assertEqual(result["review_route"], "single_model_no_second_pass")

    def test_single_model_mode_does_not_infer_missing_approach(self):
        candidate = dict(
            self.zone, boundary_status="clear", confidence=0.9,
            evidence="Visible sharp departure",
        )
        result = visual_replay.build_single_model_review(candidate)
        self.assertEqual(result["approach"], "uncertain")
        self.assertIsNone(result["criteria"]["approach"])
        self.assertIn("remains unknown", result["unknown_reason"])

    def test_single_model_summary_policy_is_explicit_and_not_independent(self):
        details = visual_replay.review_policy_for_mode([
            {"status": "SINGLE_MODEL_HISTORICAL_ACCEPTED"},
            {"status": "SINGLE_MODEL_HISTORICAL_ACCEPTED"},
        ], require_independent_review=False)
        self.assertEqual(details["policy"], "single_model_historical_backtest")
        self.assertEqual(details["second_pass_requests"], 0)
        self.assertEqual(details["independent_reviews"], 0)
        self.assertEqual(details["single_model_candidates"], 2)
        self.assertIn("not independent", details["provenance"])

    def test_same_provider_cannot_be_accepted_as_independent(self):
        review = {"vision_provider": "gemini", "vision_model": "gemini-3.5-flash-lite",
                  "review_independent": False, "departure": "sharp",
                  "zone_readability": "clear", "zone_boundary_agreement": "agree"}
        self.assertEqual(visual_replay.classify_visual_review(self.zone, review), "REVIEW_UNAVAILABLE")

    def test_different_provider_is_required_even_if_provider_claims_independent(self):
        review = {"vision_provider": "gemini", "vision_model": "other-gemini-model",
                  "review_independent": True, "departure": "sharp",
                  "zone_readability": "clear", "zone_boundary_agreement": "agree"}
        self.assertEqual(visual_replay.classify_visual_review(self.zone, review), "REVIEW_UNAVAILABLE")

    def test_distinct_gemini_model_last_resort_is_independent(self):
        review = {
            "vision_provider": "gemini", "vision_model": "gemini-3.5-flash",
            "review_independent": True,
            "review_independence_type": "different_model_same_provider",
            "departure": "sharp", "zone_readability": "clear",
            "zone_boundary_agreement": "agree",
        }
        self.assertEqual(
            visual_replay.classify_visual_review(self.zone, review),
            "VISUAL_REVIEW_AGREED",
        )

    def test_same_gemini_model_is_not_independent_even_with_last_resort_label(self):
        review = {
            "vision_provider": "gemini", "vision_model": "gemini-3.5-flash-lite",
            "review_independent": True,
            "review_independence_type": "different_model_same_provider",
            "departure": "sharp", "zone_readability": "clear",
            "zone_boundary_agreement": "agree",
        }
        self.assertEqual(
            visual_replay.classify_visual_review(self.zone, review),
            "REVIEW_UNAVAILABLE",
        )

    def test_distinct_independent_provider_can_agree(self):
        review = {"vision_provider": "openrouter", "vision_model": "google/gemma-3-27b-it:free",
                  "review_independent": True, "departure": "sharp",
                  "zone_readability": "clear", "zone_boundary_agreement": "agree"}
        self.assertEqual(visual_replay.classify_visual_review(self.zone, review), "VISUAL_REVIEW_AGREED")


    def test_review_policy_reports_actual_fallback_and_partial_outcome(self):
        details = visual_replay.build_review_policy([
            {"review_route": "independent_openrouter_fallback_after_groq",
             "review_independent": True,
             "review_independence_type": "different_provider",
             "review_attempts": [
                 {"provider": "groq", "status": "failed", "error": "HTTP 403 1010"},
                 {"provider": "openrouter", "status": "success", "error": ""},
             ]},
            {"review_route": "unavailable", "review_independent": False,
             "review_independence_type": "unknown",
             "review_attempts": [
                 {"provider": "groq", "status": "failed", "error": "HTTP 429"},
                 {"provider": "openrouter", "status": "failed", "error": "timeout"},
             ]},
        ])
        self.assertEqual(details["status"], "independent_review_partially_completed")
        self.assertEqual(details["independent_reviews"], 1)
        self.assertEqual(details["attempts_by_provider"], {"groq": 2, "openrouter": 2})
        self.assertEqual(details["independence_type_counts"],
                         {"different_provider": 1, "unknown": 1})
        self.assertIn("automatic OpenRouter fallback", details["policy"])
        self.assertEqual(len(details["fallback_failures"]), 3)

if __name__ == "__main__":
    unittest.main()
