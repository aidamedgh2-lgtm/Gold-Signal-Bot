"""Minimal Groq vision client for independent chart review."""
import base64
import io
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from PIL import Image
import urllib.error
import urllib.request

API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "qwen/qwen3.8-27b"
MAX_GROQ_INPUT_TOKENS = 4000
GROQ_TARGET_INPUT_TOKENS = 4000
GROQ_MAX_IMAGE_WIDTH = 896
GROQ_MAX_IMAGE_HEIGHT = 672
GROQ_JPEG_QUALITY = 94
# One request per minute and a sub-1,000 completion ceiling stay below the
# observed 1,000 output-token/minute model-tier limit during historical replay.
GROQ_MIN_REQUEST_INTERVAL_SECONDS = max(0.0, float(os.environ.get("GROQ_MIN_REQUEST_INTERVAL_SECONDS", "60")))
GROQ_MAX_429_RETRIES = max(0, int(os.environ.get("GROQ_MAX_429_RETRIES", "2")))
GROQ_MAX_RETRY_AFTER_SECONDS = 90.0
GROQ_MAX_COMPLETION_TOKENS = 900
_GROQ_REQUEST_LOCK = threading.Lock()
_GROQ_LAST_REQUEST_STARTED = None


def _wait_for_groq_request_slot():
    """Serialize calls and enforce a minimum interval between requests."""
    global _GROQ_LAST_REQUEST_STARTED
    with _GROQ_REQUEST_LOCK:
        now = time.monotonic()
        if _GROQ_LAST_REQUEST_STARTED is not None:
            wait = GROQ_MIN_REQUEST_INTERVAL_SECONDS - (now - _GROQ_LAST_REQUEST_STARTED)
            if wait > 0:
                time.sleep(wait)
                now = time.monotonic()
        _GROQ_LAST_REQUEST_STARTED = now


def _groq_retry_delay(exc, detail, retry_number):
    """Return a bounded delay, or None when a provider hint exceeds the wait budget."""
    headers = getattr(exc, "headers", None)
    retry_after = headers.get("Retry-After") if headers is not None else None
    if retry_after:
        try:
            delay = max(0.0, float(retry_after))
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(retry_after)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                delay = max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                delay = None
        if delay is not None:
            return delay if delay <= GROQ_MAX_RETRY_AFTER_SECONDS else None
    match = re.search(r"try again in\\s+([0-9]+(?:\\.[0-9]+)?)\\s*s", detail, re.IGNORECASE)
    if match:
        delay = max(0.0, float(match.group(1)))
        return delay if delay <= GROQ_MAX_RETRY_AFTER_SECONDS else None
    return min(30.0, float(2 ** (retry_number + 1)))


def _is_groq_daily_quota_error(detail):
    lowered = detail.lower()
    return "free-models-per-day" in lowered or "daily limit" in lowered or "per-day quota" in lowered


def prepare_groq_image(image_bytes):
    """Normalize chart images to a sharp, bounded JPEG before token estimation/upload.

    Aspect ratio is preserved and images are never enlarged or cropped. High
    quality 4:4:4 JPEG keeps candle bodies, wicks, zone edges and price details
    legible while bounding image-token cost for every Groq caller.
    """
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ValueError("A non-empty image is required")
    try:
        with Image.open(io.BytesIO(image_bytes)) as source:
            image = source.convert("RGB")
            image.thumbnail(
                (GROQ_MAX_IMAGE_WIDTH, GROQ_MAX_IMAGE_HEIGHT),
                Image.Resampling.LANCZOS,
            )
            output = io.BytesIO()
            image.save(
                output, format="JPEG", quality=GROQ_JPEG_QUALITY,
                subsampling=0, optimize=True,
            )
            return output.getvalue()
    except (OSError, ValueError) as exc:
        raise ValueError("Groq image must be a valid decodable image") from exc


def _estimate_normalized_input_tokens(prompt, image_bytes):
    if not isinstance(prompt, str):
        raise TypeError("Groq prompt must be text")
    with Image.open(io.BytesIO(image_bytes)) as image:
        width, height = image.size
    text_tokens = math.ceil(len(prompt.encode("utf-8")) / 3)
    image_tokens = math.ceil((width * height) / 256)
    return text_tokens + image_tokens + 128


def estimate_groq_input_tokens(prompt, image_bytes):
    """Estimate the exact bounded image representation used by the Groq client."""
    normalized = prepare_groq_image(image_bytes)
    return _estimate_normalized_input_tokens(prompt, normalized)


def generate_json(prompt, image_bytes, schema, api_key, model=DEFAULT_MODEL, timeout=60):
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing")
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ValueError("A non-empty image is required")
    image_bytes = prepare_groq_image(image_bytes)
    estimated_input_tokens = _estimate_normalized_input_tokens(prompt, image_bytes)
    if estimated_input_tokens > MAX_GROQ_INPUT_TOKENS:
        raise ValueError(
            f"Groq input budget exceeded: estimated {estimated_input_tokens} tokens; "
            f"limit is {MAX_GROQ_INPUT_TOKENS}"
        )
    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + base64.b64encode(image_bytes).decode("ascii")
                }},
            ],
        }],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_completion_tokens": GROQ_MAX_COMPLETION_TOKENS,
    }
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Gold-Signal-Bot/1.0 (+https://github.com/aidamedgh2-lgtm/Gold-Signal-Bot)",
        },
        method="POST",
    )
    payload = None
    for attempt in range(GROQ_MAX_429_RETRIES + 1):
        _wait_for_groq_request_slot()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if (exc.code == 429 and attempt < GROQ_MAX_429_RETRIES
                    and not _is_groq_daily_quota_error(detail)):
                retry_delay = _groq_retry_delay(exc, detail, attempt)
                if retry_delay is None:
                    raise RuntimeError(
                        "Groq 429 retry skipped: provider Retry-After hint exceeds "
                        f"{GROQ_MAX_RETRY_AFTER_SECONDS:.0f}s safety limit"
                    ) from exc
                print(f"[visual_replay] groq_429_retry attempt={attempt + 1} sleep_seconds={retry_delay:.1f}/{GROQ_MAX_RETRY_AFTER_SECONDS:.0f}", flush=True)
                time.sleep(retry_delay)
                continue
            try:
                error_payload = json.loads(detail)
                error = error_payload.get("error", {}) if isinstance(error_payload, dict) else {}
                if not isinstance(error, dict):
                    error = {}
                message = error.get("message") or detail[:400]
                code = error.get("code") or error.get("type") or ""
            except (ValueError, AttributeError):
                message, code = detail[:400] or str(exc), ""
            raise RuntimeError(
                "Groq API request failed (HTTP " + str(exc.code) + ", "
                + str(code) + "): " + str(message)
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Groq API network error: " + str(exc.reason)) from exc
    if payload is None:
        raise RuntimeError("Groq API request failed without a response payload")

    usage = payload.get("usage") or {}
    actual_input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
    if actual_input_tokens is not None:
        actual_input_tokens = int(actual_input_tokens)
        if actual_input_tokens > MAX_GROQ_INPUT_TOKENS:
            raise RuntimeError(
                f"Groq provider reported {actual_input_tokens} input tokens; "
                f"limit is {MAX_GROQ_INPUT_TOKENS}"
            )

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
    result["_estimated_input_tokens"] = estimated_input_tokens
    if actual_input_tokens is not None:
        result["_usage_prompt_tokens"] = actual_input_tokens
    result["_vision_model"] = payload.get("model", model)
    return result
