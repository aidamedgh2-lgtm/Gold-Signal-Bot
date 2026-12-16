"""Minimal Gemini Developer API client for image-grounded JSON output.

Uses the free-tier compatible generateContent REST endpoint. API keys are sent
in the x-goog-api-key header and are never placed in URLs or log messages.
"""
import json
import hashlib
from collections import OrderedDict
import urllib.error
import urllib.request
import socket
import time
import os
from pathlib import Path

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models/"

# Exact-request cache for duplicate charts within one replay process.
_RESPONSE_CACHE = OrderedDict()
_RESPONSE_CACHE_MAX = 128
_DISK_CACHE_MAX = 1000
_REQUEST_COUNT = 0
_REQUEST_BUDGET = max(1, int(os.environ.get("GEMINI_MAX_REQUESTS", "250")))
_MIN_REQUEST_INTERVAL_SECONDS = max(0.0, float(os.environ.get("GEMINI_MIN_REQUEST_INTERVAL_SECONDS", "5.2")))
_LAST_REQUEST_AT = 0.0


def _throttle_request():
    """Stay below the free-tier per-minute quota across detector and review calls."""
    global _LAST_REQUEST_AT
    now = time.monotonic()
    wait = _MIN_REQUEST_INTERVAL_SECONDS - (now - _LAST_REQUEST_AT)
    if _LAST_REQUEST_AT and wait > 0:
        time.sleep(wait)
    _LAST_REQUEST_AT = time.monotonic()


def request_usage():
    return {"requests": _REQUEST_COUNT, "budget": _REQUEST_BUDGET,
            "remaining": max(0, _REQUEST_BUDGET - _REQUEST_COUNT)}


def _disk_cache_file():
    return Path(os.environ.get("GEMINI_CACHE_DIR", ".cache/gemini-vision")) / "responses.json"


def _read_disk_cache(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_disk_cache(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Bound cache growth and write atomically so an interrupted runner cannot
    # leave a partially written JSON cache.
    if len(data) > _DISK_CACHE_MAX:
        data = dict(list(data.items())[-_DISK_CACHE_MAX:])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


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


def _quota_kind(error, message):
    """Classify Gemini 429s from structured quota IDs and explicit message text."""
    details = error.get("details", []) if isinstance(error, dict) else []
    quota_ids = []
    for item in details if isinstance(details, list) else []:
        if isinstance(item, dict):
            for violation in item.get("violations", []) or []:
                if isinstance(violation, dict) and violation.get("quotaId"):
                    quota_ids.append(str(violation["quotaId"]))
    text = " ".join([message or "", *quota_ids]).lower().replace("-", "_").replace(" ", "_")
    if any(token in text for token in ("per_day", "perday", "daily", "requestsperday", "quota_exceeded_for_day")):
        return "daily"
    if any(token in text for token in ("per_minute", "perminute", "rpm", "tokensperminute", "requestsperminute", "per_1m")):
        return "transient"
    return "unknown"


def _retry_delay(headers, attempt, quota_kind):
    retry_after = headers.get("Retry-After") if headers else None
    try:
        return min(max(float(retry_after), 1.0), 90.0) if retry_after else (
            60.0 if quota_kind == "transient" else min(15.0 * (2 ** attempt), 60.0)
        )
    except (TypeError, ValueError):
        return min(15.0 * (2 ** attempt), 60.0)


def generate_json(prompt, image_bytes, schema, api_key, model, timeout=60, max_output_tokens=1800):
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing")
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ValueError("A non-empty image is required")
    if not isinstance(schema, dict):
        raise ValueError("A JSON schema is required")

    cache_key = _cache_key(prompt, image_bytes, schema, api_key, model, max_output_tokens)
    bypass_cache = os.environ.get("VISION_CACHE_BYPASS", "").strip().lower() in ("1", "true", "yes")
    if not bypass_cache and cache_key in _RESPONSE_CACHE:
        _RESPONSE_CACHE.move_to_end(cache_key)
        return json.loads(json.dumps(_RESPONSE_CACHE[cache_key]))

    disk_path = _disk_cache_file()
    # Read existing entries for safe writes, but never return a cache hit when bypass is enabled.
    disk_cache = _read_disk_cache(disk_path)
    if not bypass_cache:
        if cache_key in disk_cache:
            result = disk_cache[cache_key]
            _RESPONSE_CACHE[cache_key] = result
            _RESPONSE_CACHE.move_to_end(cache_key)
            return json.loads(json.dumps(result))

    import base64
    global _REQUEST_COUNT
    if _REQUEST_COUNT >= _REQUEST_BUDGET:
        raise RuntimeError(
            f"GEMINI_BUDGET_EXHAUSTED: used {_REQUEST_COUNT} of "
            f"{_REQUEST_BUDGET} uncached requests"
        )
    _REQUEST_COUNT += 1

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
        _throttle_request()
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
                error = {}
                message, status = detail[:400] or str(exc), ""
            if exc.code == 429:
                quota_kind = _quota_kind(error, message)
                if quota_kind != "daily" and attempt < 2:
                    time.sleep(_retry_delay(exc.headers, attempt, quota_kind))
                    continue
                marker = "GEMINI_QUOTA_EXHAUSTED" if quota_kind == "daily" else "GEMINI_429_RETRY_EXHAUSTED"
                raise RuntimeError(
                    f"{marker}: Gemini API request failed (HTTP 429, {status}): {message}"
                ) from exc
            if exc.code in {500, 502, 503, 504} and attempt < 2:
                retry_after = exc.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 2 ** attempt
                except (TypeError, ValueError):
                    delay = 2 ** attempt
                # Short bounded retry: transient reviewer failures never poison
                # the primary detector or stall the replay for long periods.
                time.sleep(min(max(delay, 1.0), 3.0))
                continue
            raise RuntimeError(
                f"Gemini API request failed (HTTP {exc.code}, {status}): {message}"
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            if attempt < 2:
                time.sleep(min(2 ** attempt, 3))
                continue
            raise RuntimeError(f"Gemini API read timeout after retries: {exc}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)) and attempt < 2:
                time.sleep(min(2 ** attempt, 3))
                continue
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise RuntimeError(f"Gemini API read timeout after retries: {exc.reason}") from exc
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
    disk_cache[cache_key] = result
    _write_disk_cache(disk_path, disk_cache)
    return result
