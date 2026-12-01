import unittest
from unittest.mock import patch

from services.independent_review import assess_candidate_independently


class IndependentVisualReviewTests(unittest.TestCase):
    def setUp(self):
        self.bars = [{"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 0, "close": 1}]
        self.zone = {"direction": "DEMAND", "low": 0.5, "high": 1.0, "detector_provider": "gemini"}

    @patch("services.independent_review.assess_candidate")
    def test_gemini_detector_is_reviewed_by_openrouter_only(self, mocked):
        mocked.return_value = {"departure": "sharp", "zone_readability": "clear", "vision_provider": "openrouter"}
        result = assess_candidate_independently(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
            openrouter_model="nvidia/nemotron-3.5-super-vl:free",
        )
        self.assertTrue(result["provider_independent"])
        args, kwargs = mocked.call_args
        self.assertIsNone(args[2])
        self.assertEqual(kwargs["openrouter_api_key"], "o")

    @patch("services.independent_review.assess_candidate")
    def test_openrouter_detector_is_reviewed_by_gemini_only(self, mocked):
        zone = dict(self.zone, detector_provider="openrouter")
        mocked.return_value = {"departure": "sharp", "zone_readability": "clear", "vision_provider": "gemini"}
        result = assess_candidate_independently(
            self.bars, zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertTrue(result["provider_independent"])
        args, kwargs = mocked.call_args
        self.assertEqual(args[2], "g")
        self.assertIsNone(kwargs["openrouter_api_key"])

    def test_missing_alternate_provider_fails_closed(self):
        result = assess_candidate_independently(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key=None,
        )
        self.assertFalse(result["provider_independent"])
        self.assertEqual(result["vision_provider"], "unavailable")

    @patch("services.independent_review.assess_candidate")
    def test_same_provider_review_is_not_accepted(self, mocked):
        mocked.return_value = {"departure": "sharp", "zone_readability": "clear", "vision_provider": "gemini"}
        result = assess_candidate_independently(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["provider_independent"])
        self.assertEqual(result["zone_readability"], "unclear")

    @patch("services.independent_review.assess_candidate", side_effect=RuntimeError("provider failed"))
    def test_reviewer_failure_fails_closed(self, mocked):
        result = assess_candidate_independently(
            self.bars, self.zone, gemini_api_key="g", openrouter_api_key="o",
        )
        self.assertFalse(result["provider_independent"])
        self.assertEqual(result["vision_provider"], "unavailable")
        self.assertIn("provider failed", result["error"])


if __name__ == "__main__":
    unittest.main()
