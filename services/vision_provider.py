"""Provider routing for chart vision: Gemini primary, OpenAI automatic fallback."""
import json
import os
import urllib.error
import urllib.request

from services.gemini_http import generate_json as generate_gemini_json

_OPENAI_REQUESTS = 0
_GEMINI_REQUESTS = 0


def provider_usage():
    return {
        "gemini_requests": _GEMINI_REQUESTS,
        "openai_requests": _OPENAI_REQUESTS,
    }


def _generate_openai_json(prompt, image_bytes, schema, api_key, model, timeout=60):
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is missing")
    import base64

    body = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {
                    "url": "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii"),
                    "detail": "high",
                }},
            ],
        }],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "chart_vision_assessment",
                "strict": True,
                "schema": schema,
            },
        },
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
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
            f"OpenAI API request failed (HTTP {exc.code}, {code}): {message}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"OpenAI API network error: {exc.reason}") from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI returned no response choices")
    message = choices[0].get("message") or {}
    if message.get("refusal"):
        raise RuntimeError("OpenAI refused chart assessment: " + str(message["refusal"])[:300])
    raw = message.get("content")
    if not isinstance(raw, str) or not raw.strip():
        raise RuntimeError("OpenAI returned no JSON content")
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("OpenAI returned invalid JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("OpenAI JSON response must be an object")
    return result


def generate_json_with_fallback(
    prompt, image_bytes, schema, gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite", openai_api_key=None,
    openai_model=None, timeout=60,
):
    """Use Gemini first; on provider failure, retry the same task with OpenAI."""
    global _GEMINI_REQUESTS, _OPENAI_REQUESTS
    openai_model = openai_model or os.environ.get(
        "OPENAI_VISION_MODEL", "gpt-4.1-mini"
    )
    errors = []

    if gemini_api_key:
        try:
            result = generate_gemini_json(
                prompt, image_bytes, schema, gemini_api_key,
                gemini_model, timeout=timeout,
            )
            _GEMINI_REQUESTS += 1
            result["_vision_provider"] = "gemini"
            return result
        except Exception as exc:
            errors.append("Gemini: " + str(exc)[:500])

    if openai_api_key:
        try:
            result = _generate_openai_json(
                prompt, image_bytes, schema, openai_api_key,
                openai_model, timeout=timeout,
            )
            _OPENAI_REQUESTS += 1
            result["_vision_provider"] = "openai"
            if errors:
                result["_fallback_reason"] = errors[-1]
            return result
        except Exception as exc:
            errors.append("OpenAI: " + str(exc)[:500])

    if not errors:
        raise RuntimeError(
            "No vision provider configured: set GEMINI_API_KEY and/or OPENAI_API_KEY"
        )
    raise RuntimeError("All configured vision providers failed. " + " | ".join(errors))
