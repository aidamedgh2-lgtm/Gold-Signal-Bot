"""Minimal Groq vision client for independent chart review."""
import base64
import json
import urllib.error
import urllib.request

API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "qwen/qwen3.8-27b"


def generate_json(prompt, image_bytes, schema, api_key, model=DEFAULT_MODEL, timeout=60):
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing")
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ValueError("A non-empty image is required")
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {
                    "url": "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
                }},
            ],
        }],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_completion_tokens": 1600,
    }
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={\n            "Authorization": "Bearer " + api_key,\n            "Content-Type": "application/json",\n            "Accept": "application/json",\n            "User-Agent": "Gold-Signal-Bot/1.0 (+https://github.com/aidamedgh2-lgtm/Gold-Signal-Bot)",\n        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            error = json.loads(detail).get("error", {})
            message = error.get("message") or detail[:400]
            code = error.get("code") or error.get("type") or ""
        except (ValueError, AttributeError):
            message, code = detail[:400] or str(exc), ""
        raise RuntimeError("Groq API request failed (HTTP " + str(exc.code) + ", " + str(code) + "): " + str(message)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Groq API network error: " + str(exc.reason)) from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("Groq returned no response choices: " + str(payload.get("error") or payload)[:400])
    raw = (choices[0].get("message") or {}).get("content")
    if isinstance(raw, list):
        raw = "".join(part.get("text", "") for part in raw if isinstance(part, dict))
    if not isinstance(raw, str) or not raw.strip():
        raise RuntimeError("Groq returned no JSON content")
    try:
        result = json.loads(raw.strip())
    except ValueError as exc:
        raise RuntimeError("Groq returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Groq JSON response must be an object")
    result["_vision_provider"] = "groq"
    result["_vision_model"] = payload.get("model", model)
    return result
