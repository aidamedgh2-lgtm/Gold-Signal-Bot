"""Free-tier vision routing: Gemini primary, Groq Qwen vision fallback.

No paid-provider fallback is configured. Every uncached request is bounded by
both a shared replay budget and provider-specific request caps.
"""
import hashlib
import json
import os
import urllib.error
import urllib.request
import time
from pathlib import Path

from services.gemini_http import generate_json as generate_gemini_json, request_usage

_TOTAL_REQUESTS = 0
_TOTAL_BUDGET = max(1, int(os.environ.get("VISION_MAX_TOTAL_REQUESTS", "350")))
_GROQ_REQUESTS = 0
_GROQ_BUDGET = max(1, int(os.environ.get("GROQ_MAX_REQUESTS", "30")))
_GROQ_MIN_INTERVAL_SECONDS = 60.0
_LAST_GROQ_REQUEST = None
_DISABLED_PROVIDERS = set()
_GROQ_MODEL_DEFAULT = "qwen/qwen3.8-27b"


def provider_usage():
    return {
        "total_uncached_requests": _TOTAL_REQUESTS,
        "total_request_budget": _TOTAL_BUDGET,
        "gemini_attempts": request_usage()["requests"],
        "groq_attempts": _GROQ_REQUESTS,
        "groq_request_budget": _GROQ_BUDGET,
        "disabled_providers": sorted(_DISABLED_PROVIDERS),
    }


def _cache_path():
    return Path(os.environ.get("GEMINI_CACHE_DIR", ".cache/gemini-vision")) / "provider-responses.json"


def _cache_key(provider, model, prompt, image_bytes, schema):
    digest = hashlib.sha256()
    for part in (
        provider.encode("utf-8"),
        model.encode("utf-8"),
        prompt.encode("utf-8"),
        image_bytes,
        json.dumps(schema, sort_keys=True, separators=(",", ":")).encode("utf-8"),
    ):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def _cache_get(key):
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
        value = data.get(key) if isinstance(data, dict) else None
        return json.loads(json.dumps(value)) if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _cache_put(key, value):
    path = _cache_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[key] = value
    if len(data) > 1000:
        data = dict(list(data.items())[-1000:])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _wait_for_groq_slot():
    """Stay well below the free plan's image-token throughput limit."""
    global _LAST_GROQ_REQUEST
    now = time.monotonic()
    if _LAST_GROQ_REQUEST is not None:
        delay = _GROQ_MIN_INTERVAL_SECONDS - (now - _LAST_GROQ_REQUEST)
        if delay > 0:
            time.sleep(delay)
    _LAST_GROQ_REQUEST = time.monotonic()


def _generate_groq_json(prompt, image_bytes, schema, api_key, model, timeout=60):
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing")
    import base64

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
        "max_completion_tokens": 1200,
    }
    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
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
        raise RuntimeError(
            f"Groq API request failed (HTTP {exc.code}, {code}): {message}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Groq API network error: {exc.reason}") from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("Groq returned no response choices")
    raw = (choices[0].get("message") or {}).get("content")
    if not isinstance(raw, str) or not raw.strip():
        raise RuntimeError("Groq returned no JSON content")
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("Groq returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Groq JSON response must be an object")
    return result


def generate_json_with_fallback(
    prompt, image_bytes, schema, gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite", groq_api_key=None,
    groq_model=None, timeout=60,
):
    """Use Gemini first; fall back to Groq only if Gemini fails."""
    global _TOTAL_REQUESTS, _GROQ_REQUESTS
    groq_model = groq_model or os.environ.get("GROQ_VISION_MODEL", _GROQ_MODEL_DEFAULT)
    providers = []
    if gemini_api_key:
        providers.append(("gemini", gemini_model))
    if groq_api_key:
        providers.append(("groq", groq_model))
    if not providers:
        raise RuntimeError("No free vision credentials configured: add GEMINI_API_KEY and/or GROQ_API_KEY")

    errors = []
    for provider, model in providers:
        if provider in _DISABLED_PROVIDERS:
            errors.append(f"{provider}: disabled after quota/rate-limit response")
            continue
        key = _cache_key(provider, model, prompt, image_bytes, schema)
        cached = _cache_get(key)
        if cached is not None:
            return cached

        if _TOTAL_REQUESTS >= _TOTAL_BUDGET:
            errors.append(f"{provider}: VISION_TOTAL_BUDGET_EXHAUSTED ({_TOTAL_REQUESTS}/{_TOTAL_BUDGET})")
            break
        if provider == "groq" and _GROQ_REQUESTS >= _GROQ_BUDGET:
            errors.append(f"Groq: GROQ_BUDGET_EXHAUSTED ({_GROQ_REQUESTS}/{_GROQ_BUDGET})")
            continue

        if provider == "gemini":
            before = request_usage()["requests"]
            try:
                result = generate_gemini_json(
                    prompt, image_bytes, schema, gemini_api_key, model,
                    timeout=timeout,
                )
                used = request_usage()["requests"] - before
                _TOTAL_REQUESTS += max(0, used)
                result["_vision_provider"] = "gemini"
                _cache_put(key, result)
                return result
            except Exception as exc:
                used = request_usage()["requests"] - before
                _TOTAL_REQUESTS += max(0, used)
                errors.append("Gemini: " + str(exc)[:500])
                message = str(exc).upper()
                if any(token in message for token in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE LIMIT", "GEMINI_BUDGET_EXHAUSTED")):
                    _DISABLED_PROVIDERS.add("gemini")
        else:
            _wait_for_groq_slot()
            _TOTAL_REQUESTS += 1
            _GROQ_REQUESTS += 1
            try:
                result = _generate_groq_json(
                    prompt, image_bytes, schema, groq_api_key,
                    model, timeout=timeout,
                )
                result["_vision_provider"] = "groq"
                if errors:
                    result["_fallback_reason"] = errors[-1]
                _cache_put(key, result)
                return result
            except Exception as exc:
                errors.append("Groq: " + str(exc)[:500])
                message = str(exc).upper()
                if any(token in message for token in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE LIMIT", "GROQ_BUDGET_EXHAUSTED")):
                    _DISABLED_PROVIDERS.add("groq")

    raise RuntimeError("All configured free vision providers failed. " + " | ".join(errors))
