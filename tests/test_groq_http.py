import base64
import io
import json
import unittest
import urllib.error
from email.message import Message
from PIL import Image
from unittest.mock import patch

from services.groq_http import (
    generate_json, estimate_groq_input_tokens, MAX_GROQ_INPUT_TOKENS,
    prepare_groq_image, GROQ_MAX_IMAGE_WIDTH, GROQ_MAX_IMAGE_HEIGHT,
    _groq_retry_delay, GROQ_MAX_RETRY_AFTER_SECONDS,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.payload


class GroqVisionClientTests(unittest.TestCase):
    def setUp(self):
        from services import groq_http
        groq_http._GROQ_LAST_REQUEST_STARTED = None

    def test_sends_image_and_requests_json_object(self):
        expected = {"departure": "sharp", "confidence": 0.9}
        payload = {"choices": [{"message": {"content": json.dumps(expected)}}],
                   "model": "qwen/qwen3.8-27b", "usage": {"prompt_tokens": 123}}
        image_bytes = self._png(320, 240)
        with patch("services.groq_http.urllib.request.urlopen",
                   return_value=FakeResponse(payload)) as mocked:
            result = generate_json("inspect", image_bytes, {"type": "object"},
                                   "secret-key")
        request = mocked.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")
        self.assertEqual(request.get_header("User-agent"), "Gold-Signal-Bot/1.0 (+https://github.com/aidamedgh2-lgtm/Gold-Signal-Bot)")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(body["model"], "qwen/qwen3.8-27b")
        self.assertEqual(body["response_format"]["type"], "json_object")
        image_url = body["messages"][0]["content"][1]["image_url"]["url"]
        self.assertTrue(image_url.startswith("data:image/jpeg;base64,"))
        sent_image = base64.b64decode(image_url.split(",", 1)[1])
        with Image.open(io.BytesIO(sent_image)) as sent:
            self.assertEqual(sent.format, "JPEG")
            self.assertLessEqual(sent.width, GROQ_MAX_IMAGE_WIDTH)
            self.assertLessEqual(sent.height, GROQ_MAX_IMAGE_HEIGHT)
        self.assertEqual(result["_vision_provider"], "groq")
        self.assertEqual(result["_usage_prompt_tokens"], 123)
        self.assertLessEqual(result["_estimated_input_tokens"], MAX_GROQ_INPUT_TOKENS)
        self.assertEqual(result["departure"], "sharp")

    def test_missing_key_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "GROQ_API_KEY"):
            generate_json("inspect", b"png", {"type": "object"}, None)


    @staticmethod
    def _png(width, height):
        output = io.BytesIO()
        Image.new("RGB", (width, height), "white").save(output, format="PNG")
        return output.getvalue()

    def test_preflight_estimate_keeps_groq_payload_below_4000_tokens(self):
        prompt = "Compact six-criterion review. " * 60
        image = self._png(1920, 1080)
        normalized = prepare_groq_image(image)
        with Image.open(io.BytesIO(normalized)) as sent:
            self.assertLessEqual(sent.width, GROQ_MAX_IMAGE_WIDTH)
            self.assertLessEqual(sent.height, GROQ_MAX_IMAGE_HEIGHT)
        self.assertLessEqual(estimate_groq_input_tokens(prompt, image), 4000)

    def test_smoke_test_chart_image_passes_groq_preflight(self):
        from datetime import datetime, timedelta, timezone
        from services.chart_detector import render_market_chart
        bars = []
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        price = 2000.0
        for index in range(24):
            open_price = price
            close_price = open_price + (0.8 if index % 2 == 0 else -0.55)
            bars.append({
                "time": (start + timedelta(hours=index)).isoformat(),
                "open": open_price,
                "high": max(open_price, close_price) + 0.35,
                "low": min(open_price, close_price) - 0.30,
                "close": close_price,
            })
            price = close_price
        chart, _calibration = render_market_chart(bars, "GROQ SMOKE")
        self.assertLessEqual(estimate_groq_input_tokens(
            "Inspect the candlestick chart and return compact JSON.", chart
        ), 4000)

    def test_real_chart_image_passes_groq_preflight(self):
        from services.chart_detector import render_market_chart
        bars = [
            {"time": f"2026-01-{i:02d} 00:00:00", "open": 2300+i*0.4,
             "high": 2302+i*0.4, "low": 2298+i*0.4, "close": 2301+i*0.4}
            for i in range(1, 61)
        ]
        chart, _calibration = render_market_chart(bars, "H1")
        self.assertLessEqual(estimate_groq_input_tokens(
            "Review visible supply and demand chart zones against the strategy.", chart
        ), 4000)

    def test_preflight_rejects_oversized_groq_payload_before_http_request(self):
        prompt = "x" * 12000
        image = self._png(1800, 1400)
        with patch("services.groq_http.urllib.request.urlopen") as mocked:
            with self.assertRaisesRegex(ValueError, "input budget exceeded"):
                generate_json(prompt, image, {"type": "object"}, "secret-key")
        mocked.assert_not_called()


    def test_provider_reported_input_tokens_over_limit_are_rejected(self):
        payload = {
            "choices": [{"message": {"content": json.dumps({"ok": True})}}],
            "usage": {"prompt_tokens": 5001},
        }
        image = self._png(320, 240)
        with patch("services.groq_http.urllib.request.urlopen",
                   return_value=FakeResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "provider reported 5001 input tokens"):
                generate_json("inspect", image, {"type": "object"}, "secret-key")

    def test_retries_tpm_429_after_retry_after_header(self):
        payload = {"choices": [{"message": {"content": json.dumps({"ok": True})}}]}
        headers = Message()
        headers["Retry-After"] = "2"
        error = urllib.error.HTTPError(
            "https://api.groq.com", 429, "Too Many Requests", headers,
            io.BytesIO(b'{"error":{"message":"rate limit"}}'),
        )
        with patch("services.groq_http.GROQ_MIN_REQUEST_INTERVAL_SECONDS", 0), \
             patch("services.groq_http.time.sleep") as sleep, \
             patch("services.groq_http.urllib.request.urlopen",
                   side_effect=[error, FakeResponse(payload)]) as mocked:
            result = generate_json("inspect", self._png(320, 240), {"type": "object"}, "secret-key")
        self.assertTrue(result["ok"])
        self.assertEqual(mocked.call_count, 2)
        sleep.assert_any_call(2.0)


    def test_oversized_retry_after_is_rejected_without_sleep_or_retry(self):
        error = urllib.error.HTTPError("https://api.groq.com", 429, "Too Many Requests", Message(), io.BytesIO(b'{"error":{"message":"rate limit"}}'))
        error.headers["Retry-After"] = "86400"
        self.assertIsNone(_groq_retry_delay(error, "rate limit", 0))
        with patch("services.groq_http.GROQ_MIN_REQUEST_INTERVAL_SECONDS", 0), patch("services.groq_http.time.sleep") as sleep, patch("services.groq_http.urllib.request.urlopen", side_effect=error) as mocked:
            with self.assertRaisesRegex(RuntimeError, "exceeds 90s safety limit"):
                generate_json("inspect", self._png(320, 240), {"type": "object"}, "secret-key")
        self.assertEqual(mocked.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(GROQ_MAX_RETRY_AFTER_SECONDS, 90.0)

    def test_provider_message_retry_hint_is_bounded(self):
        class FakeError(Exception):
            headers = None
        self.assertIsNone(_groq_retry_delay(FakeError(), "try again in 99999s", 0))
        self.assertEqual(_groq_retry_delay(FakeError(), "try again in 12s", 0), 12.0)

    def test_daily_quota_429_is_not_retried(self):
        error = urllib.error.HTTPError(
            "https://api.groq.com", 429, "Too Many Requests", Message(),
            io.BytesIO(b'{"error":{"message":"free-models-per-day quota reached"}}'),
        )
        with patch("services.groq_http.GROQ_MIN_REQUEST_INTERVAL_SECONDS", 0), \
             patch("services.groq_http.time.sleep") as sleep, \
             patch("services.groq_http.urllib.request.urlopen", side_effect=error) as mocked:
            with self.assertRaisesRegex(RuntimeError, "free-models-per-day"):
                generate_json("inspect", self._png(320, 240), {"type": "object"}, "secret-key")
        self.assertEqual(mocked.call_count, 1)
        sleep.assert_not_called()

    def test_minimum_interval_throttles_consecutive_requests(self):
        from services import groq_http
        with patch("services.groq_http.GROQ_MIN_REQUEST_INTERVAL_SECONDS", 5), \
             patch("services.groq_http.time.monotonic", side_effect=[100.0, 102.0, 105.0]), \
             patch("services.groq_http.time.sleep") as sleep:
            groq_http._GROQ_LAST_REQUEST_STARTED = None
            groq_http._wait_for_groq_request_slot()
            groq_http._wait_for_groq_request_slot()
        sleep.assert_called_once_with(3.0)
        groq_http._GROQ_LAST_REQUEST_STARTED = None


if __name__ == "__main__":
    unittest.main()
