"""Minimal Gemini Developer API client for image-grounded JSON output.

Uses the free-tier compatible generateContent REST endpoint. API keys are sent
in the x-goog-api-key header and are never placed in URLs or log messages.
"""
import json
import hashlib
from collections import OrderedDict
import urllib.error
import urllib.request
import time

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models/"

# Exact-request cache for duplicate charts within one replay process.
_RESPONSE_CACHE = OrderedDict()
_RESPONSE_CACHE_MAX = 128


def clear_response_cache():
    _RESPONSE_CACHE.clear()


def _cache_key(prompt, image_bytes, schema, api_key, model, max_output_tokens):
    digest = hashlib.sha256()
    parts = (
        prompt.encode("utf-8"), image_bytes,
        json.dumps(schema, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        api_key.encode("utf-8"), model.encode("utf-8"),
        str(max_output_tokens).encode("ascii"),
    )
    for part in parts:
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def generate_json(prompt, image_bytes, schema, api_key, model, timeout=60, max_output_tokens=1800):
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing")
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ValueError("A non-empty image is required")
    if not isinstance(schema, dict):
        raise ValueError("A JSON schema is required")

    cache_key = _cache_key(prompt, image_bytes, schema, api_key, model, max_output_tokens)
    if cache_key in _RESPONSE_CACHE:
        _RESPONSE_CACHE.move_to_end(cache_key)
        return json.loads(json.dumps(_RESPONSE_CACHE[cache_key]))

    import base64
    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inlineData": {
                    "mimeType": "image/png",
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }},
            ],
        }],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": max_output_tokens,
        },
    }
    request = urllib.request.Request(
        API_ROOT + model + ":generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    payload = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            try:
                error = json.loads(detail).get("error", {})
                message = error.get("message") or detail[:400]
                status = error.get("status") or ""
            except (ValueError, AttributeError):
                message, status = detail[:400] or str(exc), ""
            # Retry only transient server unavailability. Never retry 429/quota
            # failures automatically; retries cannot restore exhausted quota.
            if exc.code in {500, 502, 503, 504} and attempt < 2:
                retry_after = exc.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 2 ** (attempt + 1)
                except (TypeError, ValueError):
                    delay = 2 ** (attempt + 1)
                time.sleep(min(max(delay, 1.0), 8.0))
                continue
            raise RuntimeError(
                f"Gemini API request failed (HTTP {exc.code}, {status}): {message}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Gemini API network error: {exc.reason}") from exc

    candidates = payload.get("candidates") or []
    if not candidates:
        feedback = payload.get("promptFeedback", {})
        raise RuntimeError(
            "Gemini returned no candidate: " +
            str(feedback.get("blockReason") or "empty response")
        )
    parts = candidates[0].get("content", {}).get("parts", [])
    raw = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not raw.strip():
        raise RuntimeError("Gemini returned no JSON text")
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("Gemini returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Gemini JSON response must be an object")
    _RESPONSE_CACHE[cache_key] = json.loads(json.dumps(result))
    _RESPONSE_CACHE.move_to_end(cache_key)
    while len(_RESPONSE_CACHE) > _RESPONSE_CACHE_MAX:
        _RESPONSE_CACHE.popitem(last=False)
    return result
