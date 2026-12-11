"""Independent second-pass visual assessment with a bounded last-resort model fallback.

Gemini detections are reviewed by Groq, then OpenRouter, then (only if both fail)
a distinct Gemini model. The same-provider last resort is explicitly identified
as model-level independence and must never reuse the detector model.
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
    gemini_review_model="gemini-3.8-flash",
):
    """Prefer Groq, then OpenRouter; use a distinct Gemini model only as last resort."""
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

    def accept(review, reviewer_provider, route, *, expected_model=None,
               allow_same_provider=False, independence_type="different_provider"):
        actual_provider = str(review.get("vision_provider", "")).lower()
        actual_model = str(review.get("vision_model", "")).strip()
        if actual_provider != reviewer_provider:
            return _unavailable("review_provider_mismatch")
        if actual_provider == detector_provider:
            if not allow_same_provider:
                return _unavailable("review_provider_was_not_independent")
            if not detector_model or not actual_model:
                return _unavailable("detector_or_review_model_unknown")
            if actual_model == detector_model:
                return _unavailable("review_model_matches_detector_model")
        elif detector_model and actual_model and actual_model == detector_model:
            return _unavailable("review_model_matches_detector_model")
        if expected_model and actual_model != expected_model:
            return _unavailable("review_model_did_not_match_requested_model")
        review["review_fallback_reason"] = " | ".join(
            item["error"] for item in attempts if item.get("error")
        )
        review["review_attempts"] = attempts + [{
            "provider": reviewer_provider, "model": actual_model or expected_model or "",
            "status": "success", "error": ""
        }]
        review["review_route"] = route
        review["review_independence_type"] = independence_type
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
                attempts.append({"provider": "groq", "model": "qwen/qwen3.8-27b",
                                 "status": "rejected", "error": result.get("error", "not_independent")})
            except Exception as exc:
                attempts.append({"provider": "groq", "model": "qwen/qwen3.8-27b",
                                 "status": "failed", "error": str(exc)[:300]})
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
                attempts.append({"provider": "openrouter", "model": openrouter_model,
                                 "status": "rejected", "error": result.get("error", "not_independent")})
            except Exception as exc:
                attempts.append({"provider": "openrouter", "model": openrouter_model,
                                 "status": "failed", "error": str(exc)[:300]})

        # Last resort: same Gemini API/key as the detector, but a distinct model.
        # This is attempted only after both preferred independent providers have
        # failed or were not configured, and remains subject to gemini_http's
        # shared GEMINI_MAX_REQUESTS budget.
        if gemini_api_key:
            if not detector_model:
                attempts.append({"provider": "gemini", "model": gemini_review_model,
                                 "status": "skipped",
                                 "error": "last-resort Gemini review skipped: detector model is unknown"})
            elif not gemini_review_model or gemini_review_model == detector_model:
                attempts.append({"provider": "gemini", "model": gemini_review_model or "",
                                 "status": "skipped",
                                 "error": "last-resort Gemini review requires a model different from detector_model"})
            else:
                try:
                    review = assess_candidate(
                        bars, clean_zone, gemini_api_key, gemini_review_model,
                        m15_bars=m15_bars,
                    )
                    result = accept(
                        review, "gemini",
                        "independent_gemini_last_resort_after_groq_openrouter",
                        expected_model=gemini_review_model,
                        allow_same_provider=True,
                        independence_type="different_model_same_provider",
                    )
                    if result.get("review_independent"):
                        return result
                    attempts.append({"provider": "gemini", "model": gemini_review_model,
                                     "status": "rejected", "error": result.get("error", "not_independent")})
                except Exception as exc:
                    attempts.append({"provider": "gemini", "model": gemini_review_model,
                                     "status": "failed", "error": str(exc)[:300]})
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
        attempts.append({"provider": "gemini", "model": gemini_model,
                         "status": "rejected", "error": result.get("error", "not_independent")})
    except Exception as exc:
        attempts.append({"provider": "gemini", "model": gemini_model,
                         "status": "failed", "error": str(exc)[:300]})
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
