import io
import json
import os
import tempfile
import urllib.error
import unittest
from unittest.mock import patch

from services.gemini_http import generate_json, clear_response_cache, _throttle_request


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return self.payload


class GeminiClientTests(unittest.TestCase):
    def setUp(self):
        clear_response_cache()
        self.tempdir = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"GEMINI_CACHE_DIR": self.tempdir.name})
        self.env.start()
        self.interval = patch("services.gemini_http._MIN_REQUEST_INTERVAL_SECONDS", 0.0)
        self.interval.start()
        self.last_request = patch("services.gemini_http._LAST_REQUEST_AT", 0.0)
        self.last_request.start()

    def tearDown(self):
        clear_response_cache()
        self.env.stop()
        self.interval.stop()
        self.last_request.stop()
        self.tempdir.cleanup()

    def test_identical_successful_request_uses_cache(self):
        response = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse(response)) as mocked:
            first = generate_json("same prompt", b"same chart", {"type": "object"}, "key", "model")
            second = generate_json("same prompt", b"same chart", {"type": "object"}, "key", "model")
        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": True})
        self.assertEqual(mocked.call_count, 1)

    def test_fresh_review_bypasses_memory_and_disk_caches(self):
        response = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch.dict(os.environ, {"VISION_CACHE_BYPASS": "1"}):
            with patch("services.gemini_http.urllib.request.urlopen",
                       return_value=FakeResponse(response)) as mocked:
                first = generate_json("fresh prompt", b"fresh chart", {"type": "object"}, "key", "model")
                second = generate_json("fresh prompt", b"fresh chart", {"type": "object"}, "key", "model")
        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": True})
        self.assertEqual(mocked.call_count, 2)

    def test_cache_survives_process_memory_reset(self):
        response = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse(response)) as mocked:
            first = generate_json("persistent prompt", b"chart", {"type": "object"}, "key", "model")
            clear_response_cache()  # Simulate a fresh Python process.
            second = generate_json("persistent prompt", b"chart", {"type": "object"}, "key", "model")
        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": True})
        self.assertEqual(mocked.call_count, 1)

    def test_changed_chart_does_not_use_cached_response(self):
        response = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse(response)) as mocked:
            generate_json("same prompt", b"chart one", {"type": "object"}, "key", "model")
            generate_json("same prompt", b"chart two", {"type": "object"}, "key", "model")
        self.assertEqual(mocked.call_count, 2)

    def test_sends_image_and_json_schema_using_header_key(self):
        response = {"candidates": [{"content": {"parts": [
            {"text": '{"ok": true}'}
        ]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse(response)) as mocked:
            result = generate_json(
                "inspect chart", b"png-bytes", {"type": "object"},
                "secret-test-key", "gemini-3.5-flash-lite",
            )
        self.assertEqual(result, {"ok": True})
        request = mocked.call_args.args[0]
        self.assertEqual(request.get_header("X-goog-api-key"), "secret-test-key")
        self.assertNotIn("secret-test-key", request.full_url)
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(body["generationConfig"]["responseJsonSchema"], {"type": "object"})
        self.assertEqual(body["contents"][0]["parts"][1]["inlineData"]["mimeType"], "image/png")

    def test_global_throttle_waits_between_uncached_requests(self):
        with patch("services.gemini_http._MIN_REQUEST_INTERVAL_SECONDS", 5.2), \
             patch("services.gemini_http._LAST_REQUEST_AT", 100.0), \
             patch("services.gemini_http.time.monotonic", side_effect=[101.0, 101.1]), \
             patch("services.gemini_http.time.sleep") as sleeper:
            _throttle_request()
        sleeper.assert_called_once_with(4.2)

    def test_retries_per_minute_429_after_retry_after(self):
        limited = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 429, "Too Many Requests",
            {"Retry-After": "60"},
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"Generate content requests per minute limit exceeded"}}'),
        )
        success = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   side_effect=[limited, FakeResponse(success)]) as mocked, \
             patch("services.gemini_http.time.sleep") as sleeper:
            result = generate_json("rate limit", b"png", {"type":"object"}, "key", "model")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(60.0)

    def test_retries_ambiguous_429_with_bounded_backoff(self):
        limited = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 429, "Too Many Requests",
            {}, io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"Temporary quota limit"}}'),
        )
        success = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   side_effect=[limited, FakeResponse(success)]) as mocked, patch(
                       "services.gemini_http.time.sleep"
                   ) as sleeper:
            result = generate_json("ambiguous 429", b"png", {"type":"object"}, "key", "model")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(15.0)

    def test_daily_quota_429_is_not_retried(self):
        exhausted = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 429, "Too Many Requests",
            {},
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"Daily request quota exceeded"}}'),
        )
        with patch("services.gemini_http.urllib.request.urlopen", side_effect=exhausted) as mocked:
            with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
                generate_json("daily quota", b"png", {"type":"object"}, "key", "model")
        self.assertEqual(mocked.call_count, 1)

    def test_shared_gemini_budget_of_250_blocks_last_resort_model_before_request(self):
        with patch("services.gemini_http._REQUEST_COUNT", 250), \
             patch("services.gemini_http._REQUEST_BUDGET", 250), \
             patch("services.gemini_http.urllib.request.urlopen") as mocked:
            with self.assertRaisesRegex(RuntimeError, "GEMINI_BUDGET_EXHAUSTED.*250 of 250"):
                generate_json(
                    "last resort review", b"chart", {"type": "object"},
                    "same-gemini-key", "gemini-3.8-flash",
                )
        mocked.assert_not_called()

    def test_missing_key_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "GEMINI_API_KEY"):
            generate_json("prompt", b"image", {"type": "object"}, "", "model")

    def test_empty_candidate_fails_closed(self):
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse({"candidates": []})):
            with self.assertRaisesRegex(RuntimeError, "no candidate"):
                generate_json("prompt", b"image", {"type": "object"}, "key", "model")

    def test_invalid_json_fails_closed(self):
        response = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        with patch("services.gemini_http.urllib.request.urlopen",
                   return_value=FakeResponse(response)):
            with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
                generate_json("prompt", b"image", {"type": "object"}, "key", "model")

    def test_retries_read_timeout_then_succeeds(self):
        success = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch(
            "services.gemini_http.urllib.request.urlopen",
            side_effect=[TimeoutError("read timed out"), FakeResponse(success)],
        ) as mocked, patch("services.gemini_http.time.sleep") as sleeper:
            result = generate_json("timeout retry", b"png", {"type": "object"}, "key", "model")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(1)

    def test_retries_transient_503_but_does_not_retry_quota_errors(self):
        unavailable = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 503, "Unavailable",
            {"Retry-After": "1"}, io.BytesIO(b'{"error":{"status":"UNAVAILABLE","message":"busy"}}'),
        )
        success = {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        with patch(
            "services.gemini_http.urllib.request.urlopen",
            side_effect=[unavailable, FakeResponse(success)],
        ) as mocked, patch("services.gemini_http.time.sleep") as sleeper:
            result = generate_json("inspect", b"png", {"type": "object"}, "key", "model")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked.call_count, 2)
        sleeper.assert_called_once_with(1.0)


if __name__ == "__main__":
    unittest.main()
