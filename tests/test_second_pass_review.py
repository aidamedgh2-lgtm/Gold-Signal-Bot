import unittest
from unittest.mock import patch

from services.second_pass_review import assess_candidate_second_pass, review_is_independent


class SecondPassReviewTests(unittest.TestCase):
    def setUp(self):
        self.bars = [{"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 0, "close": 1}]
        self.zone = {
            "direction": "DEMAND", "low": 0.5, "high": 1.0,
            "detector_provider": "gemini", "detector_model": "gemini-3.5-flash-lite",
        }

    @patch("services.second_pass_review.assess_candidate")
    def test_gemini_detector_prefers_openrouter_reviewer(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "zone_readability": "clear",
            "vision_provider": "openrouter", "vision_model": "nvidia/model:free",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
            openrouter_model="openrouter/free",
        )
        self.assertTrue(result["provider_independent"])
        self.assertTrue(result["review_model_distinct"])
        self.assertTrue(review_is_independent(result))
        args, kwargs = mocked.call_args
        self.assertIsNone(args[2])
        self.assertEqual(kwargs["openrouter_api_key"], "o")

    @patch("services.second_pass_review.assess_candidate")
    def test_openrouter_failure_falls_back_to_gemini_and_discloses_it(self, mocked):
        mocked.side_effect = [
            RuntimeError("OpenRouter returned no JSON content"),
            {
                "departure": "sharp", "zone_readability": "clear",
                "vision_provider": "gemini", "vision_model": "gemini-3.5-flash-lite",
            },
        ]
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["provider_independent"])
        self.assertFalse(result["review_model_distinct"])
        self.assertFalse(review_is_independent(result))
        self.assertIn("OpenRouter returned no JSON content", result["review_fallback_reason"])
        self.assertEqual(mocked.call_count, 2)

    @patch("services.second_pass_review.assess_candidate")
    def test_openrouter_detector_prefers_gemini_reviewer(self, mocked):
        zone = dict(self.zone, detector_provider="openrouter", detector_model="openrouter/free")
        mocked.return_value = {
            "departure": "sharp", "zone_readability": "clear",
            "vision_provider": "gemini", "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertTrue(result["provider_independent"])
        self.assertTrue(result["review_model_distinct"])
        self.assertTrue(review_is_independent(result))

    @patch("services.second_pass_review.assess_candidate")
    def test_unknown_detector_provider_is_not_claimed_independent(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "zone_readability": "clear",
            "vision_provider": "gemini", "vision_model": "gemini-3.5-flash-lite",
        }
        zone = dict(self.zone, detector_provider="unknown", detector_model="")
        result = assess_candidate_second_pass(self.bars, zone, gemini_api_key="g")
        self.assertFalse(result["provider_independent"])

    def test_no_configured_provider_fails_closed(self):
        result = assess_candidate_second_pass(self.bars, self.zone)
        self.assertFalse(result["provider_independent"])
        self.assertEqual(result["vision_provider"], "unavailable")

    @patch("services.second_pass_review.assess_candidate", side_effect=RuntimeError("provider unavailable"))
    def test_all_review_providers_failing_fails_closed(self, mocked):
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["provider_independent"])
        self.assertEqual(result["vision_provider"], "unavailable")
        self.assertIn("provider unavailable", result["error"])


if __name__ == "__main__":
    unittest.main()
