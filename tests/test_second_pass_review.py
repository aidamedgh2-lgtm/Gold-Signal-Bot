import unittest
from unittest.mock import patch

from services.second_pass_review import assess_candidate_second_pass


class SecondPassReviewTests(unittest.TestCase):
    def setUp(self):
        self.bars = [{"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 0, "close": 1}]
        self.zone = {
            "direction": "DEMAND", "low": 0.5, "high": 1.0,
            "detector_provider": "gemini", "detector_model": "gemini-3.5-flash-lite",
        }

    @patch("services.second_pass_review.assess_candidate")
    def test_gemini_detection_requires_openrouter_reviewer(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "vision_provider": "openrouter",
            "vision_model": "nvidia/model:free",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "independent_openrouter")
        self.assertTrue(result["review_independent"])
        args, kwargs = mocked.call_args
        self.assertIsNone(args[2])
        self.assertEqual(kwargs["openrouter_api_key"], "o")

    @patch("services.second_pass_review.assess_candidate")
    def test_gemini_detection_uses_groq_as_independent_reviewer(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "vision_provider": "groq", "vision_model": "qwen/qwen3.8-27b",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", groq_api_key="groq-key",
            openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "independent_groq")
        self.assertTrue(result["review_independent"])
        args, kwargs = mocked.call_args
        self.assertIsNone(args[2])
        self.assertEqual(kwargs["groq_api_key"], "groq-key")
        self.assertIsNone(kwargs.get("openrouter_api_key"))

    @patch("services.second_pass_review.assess_candidate")
    def test_openrouter_detection_requires_gemini_reviewer(self, mocked):
        zone = dict(self.zone, detector_provider="openrouter", detector_model="nvidia/model:free")
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "vision_provider": "gemini",
            "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "independent_gemini")
        self.assertTrue(result["review_independent"])
        args, kwargs = mocked.call_args
        self.assertEqual(args[2], "g")
        self.assertIsNone(kwargs.get("openrouter_api_key"))

    @patch("services.second_pass_review.assess_candidate")
    def test_same_provider_result_is_rejected(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "vision_provider": "gemini",
            "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["review_independent"])
        self.assertEqual(result["review_route"], "unavailable")
        self.assertIn("review_provider_was_not_independent", result["error"])

    @patch("services.second_pass_review.assess_candidate")
    def test_same_model_result_is_rejected(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "vision_provider": "openrouter",
            "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["review_independent"])
        self.assertIn("review_model_matches_detector_model", result["error"])

    def test_unavailable_review_helper_is_fail_closed(self):
        from services.second_pass_review import unavailable_review
        result = unavailable_review("provider quota exhausted")
        self.assertFalse(result["review_independent"])
        self.assertEqual(result["vision_provider"], "unavailable")
        self.assertEqual(result["error"], "provider quota exhausted")

    def test_unknown_detector_provider_fails_closed(self):
        zone = dict(self.zone, detector_provider="unknown")
        result = assess_candidate_second_pass(self.bars, zone, gemini_api_key="g", openrouter_api_key="o")
        self.assertFalse(result["review_independent"])
        self.assertEqual(result["error"], "detector_provider_unknown")

    def test_no_alternate_provider_fails_closed_without_same_provider_fallback(self):
        result = assess_candidate_second_pass(self.bars, self.zone, gemini_api_key="g")
        self.assertFalse(result["review_independent"])
        self.assertEqual(result["error"], "independent_review_provider_not_configured")

    @patch("services.second_pass_review.assess_candidate", side_effect=RuntimeError("provider unavailable"))
    def test_alternate_provider_failure_fails_closed(self, mocked):
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["review_independent"])
        self.assertIn("provider unavailable", result["error"])
        self.assertEqual(mocked.call_count, 1)


    @patch("services.second_pass_review.assess_candidate")
    def test_groq_failure_automatically_falls_back_to_openrouter(self, mocked):
        mocked.side_effect = [
            RuntimeError("Groq API request failed (HTTP 403, 1010): Cloudflare access denied"),
            {
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree",
                "vision_provider": "openrouter", "vision_model": "google/gemma-3-27b-it:free",
            },
        ]
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g",
            groq_api_key="groq-key", openrouter_api_key="router-key",
            openrouter_model="google/gemma-3-27b-it:free",
        )
        self.assertTrue(result["review_independent"])
        self.assertEqual(result["review_route"], "independent_openrouter_fallback_after_groq")
        self.assertIn("HTTP 403", result["review_fallback_reason"])
        self.assertEqual([a["provider"] for a in result["review_attempts"]], ["groq", "openrouter"])
        self.assertEqual([a["status"] for a in result["review_attempts"]], ["failed", "success"])
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(mocked.call_args_list[1].kwargs["openrouter_api_key"], "router-key")
        self.assertIsNone(mocked.call_args_list[1].kwargs.get("groq_api_key"))

    @patch("services.second_pass_review.assess_candidate")
    def test_groq_429_and_network_errors_also_fall_back(self, mocked):
        for failure in (RuntimeError("HTTP 429 rate limit"), TimeoutError("network timeout")):
            mocked.reset_mock()
            mocked.side_effect = [failure, {
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree",
                "vision_provider": "openrouter", "vision_model": "router-model",
            }]
            result = assess_candidate_second_pass(
                self.bars, self.zone, groq_api_key="groq-key",
                openrouter_api_key="router-key",
            )
            self.assertTrue(result["review_independent"])
            self.assertEqual(result["vision_provider"], "openrouter")
            self.assertIn(str(failure), result["review_fallback_reason"])

    @patch("services.second_pass_review.assess_candidate")
    def test_all_fallback_providers_fail_and_reasons_are_preserved(self, mocked):
        mocked.side_effect = [
            RuntimeError("Groq 403 1010"),
            RuntimeError("OpenRouter 429 rate limit"),
        ]
        result = assess_candidate_second_pass(
            self.bars, self.zone, groq_api_key="groq-key",
            openrouter_api_key="router-key",
        )
        self.assertFalse(result["review_independent"])
        self.assertEqual(len(result["review_attempts"]), 2)
        self.assertIn("Groq 403", result["review_fallback_reason"])
        self.assertIn("OpenRouter 429", result["review_fallback_reason"])

class GroqRetryAfterFallbackRegressionTests(unittest.TestCase):
    @patch("services.second_pass_review.assess_candidate")
    def test_groq_retry_after_over_90_seconds_immediately_falls_back_to_openrouter(self, mocked):
        mocked.side_effect = [
            RuntimeError("Groq HTTP 429 skipped: provider Retry-After hint exceeds 90s safety limit"),
            {
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree",
                "vision_provider": "openrouter", "vision_model": "router-model",
            },
        ]
        bars = [{"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 0, "close": 1}]
        zone = {
            "direction": "DEMAND", "low": 0.5, "high": 1.0,
            "detector_provider": "gemini", "detector_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            bars, zone, groq_api_key="groq-key", openrouter_api_key="router-key",
        )
        self.assertTrue(result["review_independent"])
        self.assertEqual(result["review_route"], "independent_openrouter_fallback_after_groq")
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(mocked.call_args.kwargs["openrouter_api_key"], "router-key")
        self.assertEqual(result["review_attempts"][0]["provider"], "groq")
        self.assertEqual(result["review_attempts"][0]["status"], "failed")
        self.assertIn("exceeds 90s safety limit", result["review_attempts"][0]["error"])


if __name__ == "__main__":
    unittest.main()
