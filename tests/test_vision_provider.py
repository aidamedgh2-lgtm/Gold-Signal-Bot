import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import services.vision_provider as vision_provider
from services.vision_provider import generate_json_with_fallback


class VisionProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        vision_provider._TOTAL_REQUESTS = 0
        vision_provider._OPENROUTER_REQUESTS = 0
        vision_provider._LAST_OPENROUTER_REQUEST = None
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
    @patch("services.vision_provider._generate_openrouter_json")
    @patch("services.vision_provider._wait_for_openrouter_slot")
    def test_gemini_success_does_not_call_openrouter(self, wait_slot, openrouter, gemini):
        gemini.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", openrouter_api_key="openrouter-key",
        )
        self.assertEqual(result["_vision_provider"], "gemini")
        openrouter.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    @patch("services.vision_provider._wait_for_openrouter_slot")
    def test_gemini_quota_failure_falls_back_to_openrouter(self, wait_slot, openrouter, gemini):
        gemini.side_effect = RuntimeError("Gemini HTTP 429 RESOURCE_EXHAUSTED")
        openrouter.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", openrouter_api_key="openrouter-key",
        )
        self.assertEqual(result["_vision_provider"], "openrouter")
        self.assertIn("429", result["_fallback_reason"])
        openrouter.assert_called_once()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    @patch("services.vision_provider._wait_for_openrouter_slot")
    def test_openrouter_only_configuration_works(self, wait_slot, openrouter, gemini):
        openrouter.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema, openrouter_api_key="openrouter-key",
        )
        self.assertEqual(result["_vision_provider"], "openrouter")
        gemini.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    @patch("services.vision_provider._wait_for_openrouter_slot")
    def test_both_free_providers_fail(self, wait_slot, openrouter, gemini):
        gemini.side_effect = RuntimeError("quota exhausted")
        openrouter.side_effect = RuntimeError("rate limit 429")
        with self.assertRaisesRegex(RuntimeError, "All configured free vision providers failed"):
            generate_json_with_fallback(
                "prompt", b"image", self.schema,
                gemini_api_key="gemini-key", openrouter_api_key="openrouter-key",
            )

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    @patch("services.vision_provider._wait_for_openrouter_slot")
    def test_successful_openrouter_response_is_cached(self, wait_slot, openrouter, gemini):
        openrouter.return_value = {"zones": []}
        args = ("prompt", b"image", self.schema)
        first = generate_json_with_fallback(*args, openrouter_api_key="openrouter-key")
        second = generate_json_with_fallback(*args, openrouter_api_key="openrouter-key")
        self.assertEqual(first, second)
        openrouter.assert_called_once()
        gemini.assert_not_called()


if __name__ == "__main__":
    unittest.main()
