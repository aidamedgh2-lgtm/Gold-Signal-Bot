import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import services.vision_provider as vision_provider
from services.vision_provider import generate_json_with_fallback


class VisionProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        vision_provider._TOTAL_REQUESTS = 0
        vision_provider._GROQ_REQUESTS = 0
        vision_provider._LAST_GROQ_REQUEST = None
        vision_provider._DISABLED_PROVIDERS.clear()
        self.schema = {
            "type": "object",
            "properties": {"zones": {"type": "array"}},
            "required": ["zones"],
            "additionalProperties": False,
        }
        self.temp = tempfile.TemporaryDirectory()
        self.cache_patch = patch(
            "services.vision_provider._cache_path",
            return_value=Path(self.temp.name) / "cache.json",
        )
        self.cache_patch.start()

    def tearDown(self):
        self.cache_patch.stop()
        self.temp.cleanup()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_groq_json")
    @patch("services.vision_provider._wait_for_groq_slot")
    def test_gemini_success_does_not_call_groq(self, wait_slot, groq, gemini):
        gemini.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", groq_api_key="groq-key",
        )
        self.assertEqual(result["_vision_provider"], "gemini")
        groq.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_groq_json")
    @patch("services.vision_provider._wait_for_groq_slot")
    def test_gemini_quota_failure_falls_back_to_groq(self, wait_slot, groq, gemini):
        gemini.side_effect = RuntimeError("Gemini HTTP 429 RESOURCE_EXHAUSTED")
        groq.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", groq_api_key="groq-key",
        )
        self.assertEqual(result["_vision_provider"], "groq")
        self.assertIn("429", result["_fallback_reason"])
        groq.assert_called_once()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_groq_json")
    @patch("services.vision_provider._wait_for_groq_slot")
    def test_groq_only_configuration_works(self, wait_slot, groq, gemini):
        groq.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema, groq_api_key="groq-key",
        )
        self.assertEqual(result["_vision_provider"], "groq")
        gemini.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_groq_json")
    @patch("services.vision_provider._wait_for_groq_slot")
    def test_both_free_providers_fail(self, wait_slot, groq, gemini):
        gemini.side_effect = RuntimeError("quota exhausted")
        groq.side_effect = RuntimeError("rate limit 429")
        with self.assertRaisesRegex(RuntimeError, "All configured free vision providers failed"):
            generate_json_with_fallback(
                "prompt", b"image", self.schema,
                gemini_api_key="gemini-key", groq_api_key="groq-key",
            )

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_groq_json")
    @patch("services.vision_provider._wait_for_groq_slot")
    def test_successful_groq_response_is_cached(self, wait_slot, groq, gemini):
        groq.return_value = {"zones": []}
        args = ("prompt", b"image", self.schema)
        first = generate_json_with_fallback(*args, groq_api_key="groq-key")
        second = generate_json_with_fallback(*args, groq_api_key="groq-key")
        self.assertEqual(first, second)
        groq.assert_called_once()
        gemini.assert_not_called()


if __name__ == "__main__":
    unittest.main()
