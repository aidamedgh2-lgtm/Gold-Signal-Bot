import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import services.vision_provider as vision_provider
from services.vision_provider import generate_json_with_fallback


class VisionProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        vision_provider._TOTAL_REQUESTS = 0
        vision_provider._OPENROUTER_REQUESTS = 0
        vision_provider._CACHE_HITS = 0
        vision_provider._CACHE_MISSES = 0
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
    def test_cache_bypass_forces_fresh_gemini_request(self, openrouter, gemini):
        gemini.return_value = {"zones": []}
        args = ("fresh prompt", b"fresh image", self.schema)
        original = os.environ.get("VISION_CACHE_BYPASS")
        os.environ["VISION_CACHE_BYPASS"] = "1"
        try:
            generate_json_with_fallback(*args, gemini_api_key="gemini-key")
            generate_json_with_fallback(*args, gemini_api_key="gemini-key")
        finally:
            if original is None:
                os.environ.pop("VISION_CACHE_BYPASS", None)
            else:
                os.environ["VISION_CACHE_BYPASS"] = original
        self.assertEqual(gemini.call_count, 2)
        openrouter.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    def test_successful_gemini_response_is_reused_from_cache(self, openrouter, gemini):
        gemini.return_value = {"zones": []}
        args = ("cached prompt", b"cached image", self.schema)
        with patch.dict(os.environ, {"VISION_CACHE_BYPASS": ""}):
            first = generate_json_with_fallback(*args, gemini_api_key="gemini-key")
            second = generate_json_with_fallback(*args, gemini_api_key="gemini-key")
        self.assertEqual(first, second)
        self.assertEqual(first["_vision_provider"], "gemini")
        gemini.assert_called_once()
        openrouter.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    def test_gemini_success_does_not_call_openrouter(self, openrouter, gemini):
        gemini.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema,
            gemini_api_key="gemini-key", openrouter_api_key="openrouter-key",
        )
        self.assertEqual(result["_vision_provider"], "gemini")
        openrouter.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    def test_gemini_quota_failure_falls_back_to_openrouter(self, openrouter, gemini):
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
    def test_openrouter_only_configuration_works(self, openrouter, gemini):
        openrouter.return_value = {"zones": []}
        result = generate_json_with_fallback(
            "prompt", b"image", self.schema, openrouter_api_key="openrouter-key",
        )
        self.assertEqual(result["_vision_provider"], "openrouter")
        gemini.assert_not_called()

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    def test_both_configured_providers_fail(self, openrouter, gemini):
        gemini.side_effect = RuntimeError("quota exhausted")
        openrouter.side_effect = RuntimeError("rate limit 429")
        with self.assertRaisesRegex(RuntimeError, "All configured vision providers failed"):
            generate_json_with_fallback(
                "prompt", b"image", self.schema,
                gemini_api_key="gemini-key", openrouter_api_key="openrouter-key",
            )

    @patch("services.vision_provider.generate_gemini_json")
    @patch("services.vision_provider._generate_openrouter_json")
    def test_successful_openrouter_response_is_cached(self, openrouter, gemini):
        openrouter.return_value = {"zones": []}
        args = ("prompt", b"image", self.schema)
        first = generate_json_with_fallback(*args, openrouter_api_key="openrouter-key")
        second = generate_json_with_fallback(*args, openrouter_api_key="openrouter-key")
        self.assertEqual(first, second)
        openrouter.assert_called_once()
        gemini.assert_not_called()
        usage = vision_provider.provider_usage()
        self.assertEqual(usage["cache_hits"], 1)
        self.assertEqual(usage["cache_misses"], 1)


class OpenRouterHTTPResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.payload


class OpenRouterVisionRequestTests(unittest.TestCase):
    def test_http_503_is_retried_with_bounded_delay_then_succeeds(self):
        error = urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            503, "Service Unavailable", {},
            io.BytesIO(b'{"error":{"message":"temporary capacity issue","code":503}}'),
        )
        payload = {
            "choices": [{
                "message": {"content": json.dumps({"ok": True})},
                "finish_reason": "stop",
            }],
            "model": "nvidia/nemotron-3.5-super-vl:free",
        }
        with patch.dict(os.environ, {
            "OPENROUTER_503_MAX_RETRIES": "2",
            "OPENROUTER_503_RETRY_DELAYS_SECONDS": "2,5",
        }):
            with patch("services.vision_provider.urllib.request.urlopen",
                       side_effect=[error, OpenRouterHTTPResponse(payload)]) as mocked:
                with patch("services.vision_provider.time.sleep") as sleep:
                    result = vision_provider._generate_openrouter_json(
                        "inspect chart", b"png", {"type": "object"},
                        "router-key", "nvidia/nemotron-3.5-super-vl:free",
                    )
        self.assertTrue(result["ok"])
        self.assertEqual(mocked.call_count, 2)
        sleep.assert_called_once_with(2.0)

    def test_repeated_http_503_does_not_disable_openrouter(self):
        errors = [
            urllib.error.HTTPError(
                "https://openrouter.ai/api/v1/chat/completions",
                503, "Service Unavailable", {},
                io.BytesIO(b'{"error":{"message":"temporary outage","code":503}}'),
            )
            for _ in range(3)
        ]
        vision_provider._TOTAL_REQUESTS = 0
        vision_provider._OPENROUTER_REQUESTS = 0
        vision_provider._DISABLED_PROVIDERS.clear()
        with patch.dict(os.environ, {
            "OPENROUTER_503_MAX_RETRIES": "2",
            "OPENROUTER_503_RETRY_DELAYS_SECONDS": "0,0",
        }):
            with patch("services.vision_provider.urllib.request.urlopen",
                       side_effect=errors) as mocked:
                with patch("services.vision_provider.time.sleep"):
                    with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                        generate_json_with_fallback(
                            "inspect chart", b"png", {"type": "object"},
                            openrouter_api_key="router-key",
                        )
        self.assertEqual(mocked.call_count, 3)
        self.assertNotIn("openrouter", vision_provider._DISABLED_PROVIDERS)

    def test_default_reviewer_is_an_explicit_multimodal_model(self):
        self.assertEqual(
            vision_provider._OPENROUTER_MODEL_DEFAULT,
            "nvidia/nemotron-3.5-super-vl:free",
        )

    def test_nemotron_request_disables_reasoning_and_keeps_json_output(self):
        payload = {
            "choices": [{
                "message": {"content": json.dumps({
                    "departure": "sharp", "approach": "fast",
                    "zone_readability": "clear", "zone_boundary_agreement": "agree",
                    "confidence": 0.9, "evidence": "visible base", "unknown_reason": "",
                })},
                "finish_reason": "stop",
            }],
            "model": "nvidia/nemotron-3.5-super-vl:free",
        }
        with patch("services.vision_provider.urllib.request.urlopen",
                   return_value=OpenRouterHTTPResponse(payload)) as mocked:
            result = vision_provider._generate_openrouter_json(
                "inspect chart", b"png", {"type": "object"}, "router-key",
                "nvidia/nemotron-3.5-super-vl:free",
            )
        request = mocked.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertFalse(body["provider"]["options"]["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(body["reasoning"], {"effort": "none"})
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertEqual(body["max_tokens"], 1800)
        self.assertEqual(result["departure"], "sharp")

    def test_length_finish_reason_is_rejected_even_if_content_exists(self):
        payload = {
            "choices": [{
                "message": {"content": '{"departure":"sharp"}', "reasoning": "long"},
                "finish_reason": "length",
            }],
            "usage": {"completion_tokens": 1600},
        }
        with patch("services.vision_provider.urllib.request.urlopen",
                   return_value=OpenRouterHTTPResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "truncated.*finish_reason=length"):
                vision_provider._generate_openrouter_json(
                    "inspect", b"png", {"type": "object"}, "router-key",
                    "nvidia/nemotron-3.5-super-vl:free",
                )

    def test_missing_required_nested_json_fields_are_rejected(self):
        payload = {
            "choices": [{
                "message": {"content": json.dumps({"criteria": {"departure": 2}})},
                "finish_reason": "stop",
            }],
        }
        schema = {"type": "object", "properties": {
            "criteria": {"type": "object", "required": ["departure", "risk_reward"],
                         "properties": {"departure": {"type": "integer"},
                                        "risk_reward": {"type": ["integer", "null"]}}}
        }, "required": ["criteria"]}
        with patch("services.vision_provider.urllib.request.urlopen",
                   return_value=OpenRouterHTTPResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "missing required fields.*risk_reward"):
                vision_provider._generate_openrouter_json(
                    "inspect", b"png", schema, "router-key",
                    "nvidia/nemotron-3.5-super-vl:free",
                )

    def test_empty_reasoning_only_response_reports_finish_reason(self):
        payload = {
            "choices": [{
                "message": {"content": None, "reasoning": "internal reasoning"},
                "finish_reason": "length",
            }],
        }
        with patch("services.vision_provider.urllib.request.urlopen",
                   return_value=OpenRouterHTTPResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "finish_reason=length"):
                vision_provider._generate_openrouter_json(
                    "inspect chart", b"png", {"type": "object"}, "router-key",
                    "nvidia/nemotron-3.5-super-vl:free",
                )


if __name__ == "__main__":
    unittest.main()
