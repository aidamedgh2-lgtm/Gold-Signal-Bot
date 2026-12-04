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
    def test_primary_gemini_is_used_without_calling_backup(self, mocked):
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "vision_provider": "gemini",
            "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "primary")
        self.assertEqual(result["vision_provider"], "gemini")
        self.assertEqual(mocked.call_count, 1)
        args, kwargs = mocked.call_args
        self.assertEqual(args[2], "g")
        self.assertIsNone(kwargs["openrouter_api_key"])

    @patch("services.second_pass_review.assess_candidate")
    def test_primary_failure_uses_openrouter_backup(self, mocked):
        mocked.side_effect = [
            RuntimeError("Gemini HTTP 429 RESOURCE_EXHAUSTED"),
            {
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "vision_provider": "openrouter",
                "vision_model": "nvidia/model:free",
            },
        ]
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "backup")
        self.assertEqual(result["vision_provider"], "openrouter")
        self.assertIn("Gemini HTTP 429", result["review_fallback_reason"])
        self.assertEqual(mocked.call_count, 2)
        first_args, first_kwargs = mocked.call_args_list[0]
        self.assertEqual(first_args[2], "g")
        self.assertIsNone(first_kwargs["openrouter_api_key"])
        second_args, second_kwargs = mocked.call_args_list[1]
        self.assertIsNone(second_args[2])
        self.assertEqual(second_kwargs["openrouter_api_key"], "o")

    @patch("services.second_pass_review.assess_candidate")
    def test_detector_provider_does_not_reverse_primary_backup_order(self, mocked):
        zone = dict(self.zone, detector_provider="openrouter", detector_model="openrouter/free")
        mocked.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "vision_provider": "gemini",
            "vision_model": "gemini-3.5-flash-lite",
        }
        result = assess_candidate_second_pass(
            self.bars, zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["review_route"], "primary")
        args, kwargs = mocked.call_args
        self.assertEqual(args[2], "g")
        self.assertIsNone(kwargs["openrouter_api_key"])

    def test_openrouter_only_configuration_uses_backup(self):
        with patch("services.second_pass_review.assess_candidate") as mocked:
            mocked.return_value = {
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "vision_provider": "openrouter",
                "vision_model": "nvidia/model:free",
            }
            result = assess_candidate_second_pass(
                self.bars, self.zone, openrouter_api_key="o",
            )
        self.assertEqual(result["review_route"], "backup")
        self.assertEqual(result["vision_provider"], "openrouter")

    def test_no_configured_provider_fails_closed(self):
        result = assess_candidate_second_pass(self.bars, self.zone)
        self.assertEqual(result["vision_provider"], "unavailable")
        self.assertEqual(result["review_route"], "unavailable")

    @patch("services.second_pass_review.assess_candidate", side_effect=RuntimeError("provider unavailable"))
    def test_all_review_providers_failing_fails_closed(self, mocked):
        result = assess_candidate_second_pass(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertEqual(result["vision_provider"], "unavailable")
        self.assertIn("provider unavailable", result["error"])
        self.assertEqual(mocked.call_count, 2)


if __name__ == "__main__":
    unittest.main()
