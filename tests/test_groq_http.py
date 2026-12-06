import base64
import io
import json
import unittest
from PIL import Image
from unittest.mock import patch

from services.groq_http import (
    generate_json, estimate_groq_input_tokens, MAX_GROQ_INPUT_TOKENS,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.payload


class GroqVisionClientTests(unittest.TestCase):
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
        self.assertEqual(image_url, "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii"))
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

    def test_preflight_estimate_keeps_groq_payload_below_5000_tokens(self):
        prompt = "Compact six-criterion review. " * 60
        image = self._png(1152, 768)
        self.assertLessEqual(
            estimate_groq_input_tokens(prompt, image), MAX_GROQ_INPUT_TOKENS
        )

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


if __name__ == "__main__":
    unittest.main()
