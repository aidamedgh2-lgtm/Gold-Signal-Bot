import io
import json
import os
import tempfile
import urllib.error
import unittest
from unittest.mock import patch

from services.gemini_http import generate_json, clear_response_cache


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

    def tearDown(self):
        clear_response_cache()
        self.env.stop()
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
