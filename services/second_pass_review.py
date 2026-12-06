"""Independent second-pass visual assessment using the other configured provider.

A detector result is reviewed only by a different vision provider. There is no
same-provider fallback: if an independent reviewer is unavailable, the candidate
remains unverified and the strategy engine must fail closed.
"""
from __future__ import annotations

from services.vision_review import assess_candidate


def assess_candidate_second_pass(
    bars,
    zone,
    gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite",
    openrouter_api_key=None,
    openrouter_model="nvidia/nemotron-3.5-super-vl:free",
    groq_api_key=None,
    m15_bars=None,
):
    """Use a different provider; Groq failure automatically falls through to OpenRouter."""
    detector_provider = str(
        zone.get("detector_provider") or zone.get("vision_provider") or ""
    ).strip().lower()
    if detector_provider not in ("gemini", "openrouter"):
        return _unavailable("detector_provider_unknown")

    clean_zone = {
        key: value for key, value in zone.items()
        if key not in {"detector_provider", "detector_model"}
    }
    detector_model = str(zone.get("detector_model", "")).strip()
    attempts = []

    def accept(review, reviewer_provider, route):
        actual_provider = str(review.get("vision_provider", "")).lower()
        actual_model = str(review.get("vision_model", "")).strip()
        if actual_provider != reviewer_provider or actual_provider == detector_provider:
            return _unavailable("review_provider_was_not_independent")
        if detector_model and actual_model and actual_model == detector_model:
            return _unavailable("review_model_matches_detector_model")
        review["review_fallback_reason"] = " | ".join(
            item["error"] for item in attempts if item.get("error")
        )
        review["review_attempts"] = attempts + [{
            "provider": reviewer_provider, "status": "success", "error": ""
        }]
        review["review_route"] = route
        review["detector_provider"] = detector_provider
        review["detector_model"] = detector_model or "unknown"
        review["review_independent"] = True
        return review

    if detector_provider == "gemini":
        # Groq is the preferred second opinion. A failure of any kind (HTTP,
        # rate limit, Cloudflare, timeout, malformed response) must not block
        # the independent OpenRouter fallback.
        if groq_api_key:
            try:
                review = assess_candidate(
                    bars, clean_zone, None, "qwen/qwen3.8-27b",
                    groq_api_key=groq_api_key, m15_bars=m15_bars,
                )
                result = accept(review, "groq", "independent_groq")
                if result.get("review_independent"):
                    return result
                attempts.append({"provider": "groq", "status": "rejected",
                                 "error": result.get("error", "not_independent")})
            except Exception as exc:
                attempts.append({"provider": "groq", "status": "failed",
                                 "error": str(exc)[:300]})
        if openrouter_api_key:
            try:
                review = assess_candidate(
                    bars, clean_zone, None, openrouter_model,
                    openrouter_api_key=openrouter_api_key, m15_bars=m15_bars,
                )
                route = ("independent_openrouter_fallback_after_groq"
                         if any(item["provider"] == "groq" for item in attempts)
                         else "independent_openrouter")
                result = accept(review, "openrouter", route)
                if result.get("review_independent"):
                    return result
                attempts.append({"provider": "openrouter", "status": "rejected",
                                 "error": result.get("error", "not_independent")})
            except Exception as exc:
                attempts.append({"provider": "openrouter", "status": "failed",
                                 "error": str(exc)[:300]})
        if not attempts:
            return _unavailable("independent_review_provider_not_configured")
        return _unavailable("all_independent_review_providers_failed", attempts)

    if not gemini_api_key:
        return _unavailable("independent_review_provider_not_configured")
    try:
        review = assess_candidate(
            bars, clean_zone, gemini_api_key, gemini_model, m15_bars=m15_bars
        )
        result = accept(review, "gemini", "independent_gemini")
        if result.get("review_independent"):
            return result
        attempts.append({"provider": "gemini", "status": "rejected",
                         "error": result.get("error", "not_independent")})
    except Exception as exc:
        attempts.append({"provider": "gemini", "status": "failed",
                         "error": str(exc)[:300]})
    return _unavailable("independent_review_provider_failed", attempts)


def unavailable_review(reason):
    """Build a fail-closed review result without making another provider request."""
    return _unavailable(reason)


def _unavailable(reason, attempts=None):
    diagnostic = " | ".join(item.get("error", "") for item in (attempts or []) if item.get("error"))
    return {
        "departure": "uncertain",
        "approach": "uncertain",
        "zone_readability": "unclear",
        "vision_provider": "unavailable",
        "vision_model": "unknown",
        "review_fallback_reason": diagnostic,
        "review_attempts": attempts or [],
        "review_route": "unavailable",
        "review_independent": False,
        "confidence": 0.0,
        "evidence": "",
        "unknown_reason": reason,
        "error": reason + (": " + diagnostic if diagnostic else ""),
    }
