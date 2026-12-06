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
        ):
            result = visual_replay.review_candidate_independently(self.bars, self.zone)
        self.assertTrue(result["review_independent"])
        kwargs = mocked.call_args.kwargs
        self.assertEqual(kwargs["groq_api_key"], "groq-key")
        self.assertEqual(kwargs["openrouter_api_key"], "openrouter-key")
        self.assertEqual(kwargs["openrouter_model"], "google/gemma-3-27b-it:free")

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

    def test_distinct_independent_provider_can_agree(self):
        review = {"vision_provider": "openrouter", "vision_model": "google/gemma-3-27b-it:free",
                  "review_independent": True, "departure": "sharp",
                  "zone_readability": "clear", "zone_boundary_agreement": "agree"}
        self.assertEqual(visual_replay.classify_visual_review(self.zone, review), "VISUAL_REVIEW_AGREED")


if __name__ == "__main__":
    unittest.main()
