import base64
import json
import unittest
from unittest.mock import patch

from services.groq_http import generate_json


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
                   "model": "qwen/qwen3.8-27b"}
        with patch("services.groq_http.urllib.request.urlopen",
                   return_value=FakeResponse(payload)) as mocked:
            result = generate_json("inspect", b"png-bytes", {"type": "object"},
                                   "secret-key")
        request = mocked.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-key")\n        self.assertEqual(request.get_header("User-agent"), "Gold-Signal-Bot/1.0 (+https://github.com/aidamedgh2-lgtm/Gold-Signal-Bot)")\n        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(body["model"], "qwen/qwen3.8-27b")
        self.assertEqual(body["response_format"]["type"], "json_object")
        image_url = body["messages"][0]["content"][1]["image_url"]["url"]
        self.assertEqual(image_url, "data:image/png;base64," + base64.b64encode(b"png-bytes").decode("ascii"))
        self.assertEqual(result["_vision_provider"], "groq")
        self.assertEqual(result["departure"], "sharp")

    def test_missing_key_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "GROQ_API_KEY"):
            generate_json("inspect", b"png", {"type": "object"}, None)


if __name__ == "__main__":
    unittest.main()
