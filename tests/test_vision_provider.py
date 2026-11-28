import unittest
from unittest.mock import patch

from services.vision_provider import generate_json_with_fallback


class VisionProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        self.schema = {
            "type": "object",
            "properties": {"zones": {"type": "array"}},
            "required": ["zones"],
            "additionalProperties": False,
        }

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openai_json")
    def test_gemini_success_does_not_call_openai(self, openai, gemini):
        gemini.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", openai_api_key="openai-key",
        )
        self.assertEqual(result["_vision_provider"], "gemini")
        openai.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openai_json")
    def test_gemini_quota_failure_falls_back_to_openai(self, openai, gemini):
        gemini.side_effect = RuntimeError(
            "Gemini API request failed (HTTP 429, RESOURCE_EXHAUSTED): quota exceeded"
        )
        openai.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", openai_api_key="openai-key",
        )
        self.assertEqual(result["_vision_provider"], "openai")
        self.assertIn("429", result["_fallback_reason"])
        openai.assert_called_once()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openai_json")
    def test_openai_only_configuration_works(self, openai, gemini):
        openai.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            openai_api_key="openai-key",
        )
        self.assertEqual(result["_vision_provider"], "openai")
        gemini.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openai_json")
    def test_both_provider_failures_are_reported(self, openai, gemini):
        gemini.side_effect = RuntimeError("quota exhausted")
        openai.side_effect = RuntimeError("billing unavailable")
        with self.assertRaisesRegex(RuntimeError, "All configured vision providers failed"):
            generate_json_with_fallback(
                "prompt", b"image", self.schema,
                gemini_api_key="gemini-key", openai_api_key="openai-key",
            )


if __name__ == "__main__":
    unittest.main()
