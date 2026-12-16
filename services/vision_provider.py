"""Bounded vision routing: Gemini primary, OpenRouter free vision fallback.

OpenRouter is called only when Gemini is unavailable or fails. Responses are
cached, and free-tier calls are capped to avoid exhausting the daily allowance.
"""
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from services.gemini_http import generate_json as generate_gemini_json, request_usage

_TOTAL_REQUESTS = 0
_TOTAL_BUDGET = max(1, int(os.environ.get("VISION_MAX_TOTAL_REQUESTS", "350")))
_OPENROUTER_REQUESTS = 0
_OPENROUTER_BUDGET = max(1, int(os.environ.get("OPENROUTER_MAX_REQUESTS", "100")))
_CACHE_HITS = 0
_CACHE_MISSES = 0
_GEMINI_MODEL_REQUESTS = {}
# Isolate Gemini health state by model so a reviewer cannot disable the detector.
_DISABLED_MODELS = set()
_DISABLED_PROVIDERS = set()
_OPENROUTER_MODEL_DEFAULT = "nvidia/nemotron-3.5-super-vl:free"
_OPENROUTER_STICKY_MODEL = None


def provider_usage():
    return {
        "total_uncached_requests": _TOTAL_REQUESTS,
        "total_request_budget": _TOTAL_BUDGET,
        "gemini_attempts": request_usage()["requests"],
        "gemini_request_budget": request_usage()["budget"],
        "gemini_remaining_requests": request_usage()["remaining"],
        "gemini_model_requests": dict(sorted(_GEMINI_MODEL_REQUESTS.items())),
        "openrouter_attempts": _OPENROUTER_REQUESTS,
        "openrouter_request_budget": _OPENROUTER_BUDGET,
        "cache_hits": _CACHE_HITS,
        "cache_misses": _CACHE_MISSES,
        "disabled_providers": sorted(_DISABLED_PROVIDERS),
        "disabled_models": [
            {"provider": provider, "model": model}
            for provider, model in sorted(_DISABLED_MODELS)
        ],
        "openrouter_sticky_model": _OPENROUTER_STICKY_MODEL,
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


def _validate_required_schema_fields(value, schema, path="$"):
    """Fail closed when valid JSON omits schema-required fields."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return
    if not isinstance(value, dict):
        raise RuntimeError(f"OpenRouter JSON schema mismatch at {path}: expected object")
    # Criterion evidence is sparse by design: missing criterion-specific
    # evidence is normalized to empty text by the visual-result validator.
    required_keys = [] if path.endswith(".criterion_evidence") else schema.get("required", [])
    missing = [key for key in required_keys if key not in value]
    if missing:
        raise RuntimeError(
            f"OpenRouter JSON missing required fields at {path}: {', '.join(missing)}"
        )
    for key, child_schema in schema.get("properties", {}).items():
        if key in value:
            _validate_required_schema_fields(value[key], child_schema, path + "." + key)


def _generate_openrouter_json(prompt, image_bytes, schema, api_key, model, timeout=60):
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is missing")
    fallback_model = os.environ.get("OPENROUTER_FALLBACK_MODEL", "openrouter/free").strip() or "openrouter/free"
    global _OPENROUTER_STICKY_MODEL
    if _OPENROUTER_STICKY_MODEL:
        request_models = [_OPENROUTER_STICKY_MODEL]
    else:
        request_models = [model]
        if fallback_model != model:
            request_models.append(fallback_model)

    def make_request(request_model):
        body = {
            "model": request_model,
            "provider": {"options": {"chat_template_kwargs": {"enable_thinking": False}}},
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {
                        "url": "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")
                    }},
                ],
            }],
            "reasoning": {"effort": "none"},
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
            "max_tokens": min(1800, max(256, int(os.environ.get("OPENROUTER_MAX_OUTPUT_TOKENS", "1800")))),
        }
        return urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/aidamedgh2-lgtm/Gold-Signal-Bot",
                "X-Title": "Gold Signal Bot vision review",
            },
            method="POST",
        )

    global _TOTAL_REQUESTS, _OPENROUTER_REQUESTS
    payload = None
    routed_model = model
    for model_index, request_model in enumerate(request_models):
        if model_index > 0:
            if (_OPENROUTER_REQUESTS >= _OPENROUTER_BUDGET
                    or _TOTAL_REQUESTS >= _TOTAL_BUDGET):
                raise RuntimeError("OpenRouter fallback skipped: request budget exhausted")
            _OPENROUTER_REQUESTS += 1
            _TOTAL_REQUESTS += 1
        try:
            with urllib.request.urlopen(make_request(request_model), timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            routed_model = request_model
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            transient_status = exc.code in (408, 429, 500, 502, 503, 504)
            if transient_status and model_index == 0 and len(request_models) > 1:
                # The configured model is temporarily unavailable. Pin the
                # session to the router fallback so later images do not pay
                # again for the same failing model.
                _OPENROUTER_STICKY_MODEL = fallback_model
                continue
            try:
                error = json.loads(detail).get("error", {})
                message = error.get("message") or detail[:400]
                code = error.get("code") or error.get("type") or ""
            except (ValueError, AttributeError):
                message, code = detail[:400] or str(exc), ""
            raise RuntimeError(
                f"OpenRouter request_model={request_model} failed (HTTP {exc.code}, {code}): {message}"
            ) from exc
        except urllib.error.URLError as exc:
            if model_index == 0 and len(request_models) > 1:
                # DNS/connectivity/temporary transport failures also get one
                # router-level fallback attempt, without disabling OpenRouter.
                continue
            raise RuntimeError(f"OpenRouter request_model={request_model} network error: {exc.reason}") from exc
    if payload is None:
        raise RuntimeError("OpenRouter fallback routing ended without a response")

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("OpenRouter returned no response choices: " + str(payload.get("error") or payload)[:500])
    choice = choices[0]
    message = choice.get("message") or {}
    finish_reason = choice.get("finish_reason") or choice.get("stop_reason") or "unknown"
    usage = payload.get("usage") or {}
    if finish_reason == "length":
        raise RuntimeError(
            "OpenRouter output truncated (finish_reason=length; usage="
            + json.dumps(usage, sort_keys=True)[:400]
            + "; reasoning_present="
            + str(bool(message.get("reasoning") or message.get("reasoning_content"))) + ")"
        )
    raw = message.get("content")
    if isinstance(raw, list):
        raw = "".join(part.get("text", "") for part in raw if isinstance(part, dict))
    if not isinstance(raw, str) or not raw.strip():
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        finish = choice.get("finish_reason") or choice.get("stop_reason") or "unknown"
        refusal = message.get("refusal") or ""
        reasoning_present = bool(message.get("reasoning") or message.get("reasoning_content"))
        raise RuntimeError(
            "OpenRouter returned no JSON content (finish_reason=" + str(finish)
            + ", refusal=" + str(refusal)[:200]
            + ", reasoning_present=" + str(reasoning_present) + ")"
        )
    # Some OpenRouter vision models wrap otherwise valid JSON in Markdown fences
    # or add a short preamble despite response_format=json_object. Extract only
    # the first complete object; never attempt to repair arbitrary malformed data.
    candidate = raw.strip()
    if candidate.startswith("```"):
        candidate = candidate.split("\n", 1)[-1]
        if candidate.rstrip().endswith("```"):
            candidate = candidate.rstrip()[:-3].strip()
    try:
        result = json.loads(candidate)
    except ValueError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("OpenRouter returned invalid JSON")
        try:
            result = json.loads(candidate[start:end + 1])
        except ValueError as exc:
            raise RuntimeError("OpenRouter returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("OpenRouter JSON response must be an object")
    _validate_required_schema_fields(result, schema)
    # JSON-schema-compatible models occasionally serialize numeric confidence
    # as a numeric string. Normalize only lossless numeric strings; validation
    # still rejects non-numeric values and values outside [0, 1].
    confidence_fields = [result]
    if isinstance(result.get("zones"), list):
        confidence_fields.extend(z for z in result["zones"] if isinstance(z, dict))
    for item in confidence_fields:
        value = item.get("confidence")
        if isinstance(value, str):
            try:
                item["confidence"] = float(value.strip())
            except ValueError:
                pass
    result["_routed_model"] = payload.get("model", routed_model)
    return result


def generate_json_with_fallback(
    prompt, image_bytes, schema, gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite", openrouter_api_key=None,
    openrouter_model=None, timeout=60,
):
    """Use configured providers in Gemini-first order; callers can select OpenRouter-only by omitting Gemini credentials."""
    global _TOTAL_REQUESTS, _OPENROUTER_REQUESTS, _CACHE_HITS, _CACHE_MISSES
    openrouter_model = (
        openrouter_model
        or os.environ.get("OPENROUTER_VISION_MODEL", _OPENROUTER_MODEL_DEFAULT)
    )
    providers = []
    if gemini_api_key:
        providers.append(("gemini", gemini_model))
    if openrouter_api_key:
        providers.append(("openrouter", openrouter_model))
    if not providers:
        raise RuntimeError(
            "No vision credentials configured: add GEMINI_API_KEY and/or OPENROUTER_API_KEY"
        )

    errors = []
    for provider, model in providers:
        if provider == "gemini" and (provider, model) in _DISABLED_MODELS:
            errors.append(f"Gemini model {model}: disabled after daily quota exhaustion")
            continue
        if provider in _DISABLED_PROVIDERS:
            errors.append(f"{provider}: disabled after quota/rate-limit response")
            continue
        key = _cache_key(provider, model, prompt, image_bytes, schema)
        # Historical validation can explicitly bypass old visual decisions.
        # Normal runs keep the cache; fresh-review runs set VISION_CACHE_BYPASS=1.
        bypass_cache = os.environ.get("VISION_CACHE_BYPASS", "").strip().lower() in ("1", "true", "yes")
        cached = None if bypass_cache else _cache_get(key)
        if cached is not None:
            _CACHE_HITS += 1
            cached.setdefault("_vision_provider", provider)
            cached.setdefault("_vision_model", model)
            return cached
        _CACHE_MISSES += 1

        if _TOTAL_REQUESTS >= _TOTAL_BUDGET:
            errors.append(
                f"{provider}: VISION_TOTAL_BUDGET_EXHAUSTED ({_TOTAL_REQUESTS}/{_TOTAL_BUDGET})"
            )
            break
        if provider == "openrouter" and _OPENROUTER_REQUESTS >= _OPENROUTER_BUDGET:
            errors.append(
                f"OpenRouter: OPENROUTER_BUDGET_EXHAUSTED "
                f"({_OPENROUTER_REQUESTS}/{_OPENROUTER_BUDGET})"
            )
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
                if used:
                    _GEMINI_MODEL_REQUESTS[model] = _GEMINI_MODEL_REQUESTS.get(model, 0) + used
                result["_vision_provider"] = "gemini"
                result["_vision_model"] = gemini_model
                _cache_put(key, result)
                return result
            except Exception as exc:
                used = request_usage()["requests"] - before
                _TOTAL_REQUESTS += max(0, used)
                if used:
                    _GEMINI_MODEL_REQUESTS[model] = _GEMINI_MODEL_REQUESTS.get(model, 0) + used
                errors.append("Gemini: " + str(exc)[:500])
                message = str(exc).upper()
                # Temporary or ambiguous 429s must not permanently disable Gemini.
                if "GEMINI_QUOTA_EXHAUSTED" in message or "GEMINI_BUDGET_EXHAUSTED" in message:
                    # Disable only the exact model that exhausted its quota.
                    _DISABLED_MODELS.add(("gemini", model))
        else:
            _TOTAL_REQUESTS += 1
            _OPENROUTER_REQUESTS += 1
            try:
                result = _generate_openrouter_json(
                    prompt, image_bytes, schema, openrouter_api_key,
                    model, timeout=timeout,
                )
                result["_vision_provider"] = "openrouter"
                result["_vision_model"] = result.pop("_routed_model", openrouter_model)
                if errors:
                    result["_fallback_reason"] = errors[-1]
                _cache_put(key, result)
                return result
            except Exception as exc:
                errors.append("OpenRouter: " + str(exc)[:500])
                message = str(exc).upper()
                if any(token in message for token in (
                    "429", "402", "QUOTA", "RATE LIMIT",
                    "OPENROUTER_BUDGET_EXHAUSTED",
                )):
                    _DISABLED_PROVIDERS.add("openrouter")

    raise RuntimeError("All configured vision providers failed. " + " | ".join(errors))
