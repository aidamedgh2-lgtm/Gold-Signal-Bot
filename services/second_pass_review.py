"""Second-pass visual review with alternate-provider preference and explicit fallback disclosure."""
from __future__ import annotations

from services.vision_review import assess_candidate


def _model_key(value):
    value = str(value or "").strip().lower()
    return value.split("/", 1)[-1] if value else ""


def assess_candidate_second_pass(
    bars,
    zone,
    gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite",
    openrouter_api_key=None,
    openrouter_model="openrouter/free",
):
    detector_provider = zone.get("detector_provider", "unknown")
    detector_model = zone.get("detector_model", "")
    clean_zone = {
        key: value for key, value in zone.items()
        if key not in {"detector_provider", "detector_model"}
    }

    if detector_provider == "gemini":
        providers = ["openrouter", "gemini"]
    elif detector_provider == "openrouter":
        providers = ["gemini", "openrouter"]
    else:
        providers = ["gemini", "openrouter"]

    errors = []
    for provider in providers:
        try:
            if provider == "openrouter" and openrouter_api_key:
                review = assess_candidate(
                    bars, clean_zone, None, openrouter_model,
                    openrouter_api_key=openrouter_api_key,
                    openrouter_model=openrouter_model,
                )
            elif provider == "gemini" and gemini_api_key:
                review = assess_candidate(
                    bars, clean_zone, gemini_api_key, gemini_model,
                    openrouter_api_key=None,
                )
            else:
                continue
        except Exception as exc:
            errors.append(f"{provider}: {str(exc)[:300]}")
            continue

        review_provider = review.get("vision_provider", "unknown")
        review_model = review.get("vision_model", "")
        review["provider_independent"] = (
            detector_provider in ("gemini", "openrouter")
            and review_provider in ("gemini", "openrouter")
            and review_provider != detector_provider
        )
        review["review_model_distinct"] = (
            bool(_model_key(review_model))
            and bool(_model_key(detector_model))
            and _model_key(review_model) != _model_key(detector_model)
        )
        review["review_fallback_reason"] = "; ".join(errors)
        return review

    error = "; ".join(errors) or "no_review_provider_configured"
    return {
        "departure": "uncertain",
        "approach": "uncertain",
        "zone_readability": "unclear",
        "vision_provider": "unavailable",
        "vision_model": "unknown",
        "provider_independent": False,
        "review_model_distinct": False,
        "review_fallback_reason": "",
        "confidence": 0.0,
        "evidence": "",
        "unknown_reason": "second_pass_review_failed",
        "error": error,
    }


def review_is_independent(review):
    """Require a genuinely different provider and model before accepting review."""
    return bool(
        isinstance(review, dict)
        and review.get("provider_independent") is True
        and review.get("review_model_distinct") is True
    )
