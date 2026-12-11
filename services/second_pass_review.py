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
):
    detector_provider = str(
        zone.get("detector_provider") or zone.get("vision_provider") or ""
    ).strip().lower()
    if detector_provider not in ("gemini", "openrouter"):
        return _unavailable("detector_provider_unknown")

    clean_zone = {
        key: value for key, value in zone.items()
        if key not in {"detector_provider", "detector_model"}
    }
    if detector_provider == "gemini" and groq_api_key:
        reviewer_provider = "groq"
        api_key, model = groq_api_key, "qwen/qwen3.8-27b"
        call_args = (None, model)
        call_kwargs = {"openrouter_api_key": None, "groq_api_key": api_key}
    elif detector_provider == "gemini":
        reviewer_provider = "openrouter"
        api_key, model = openrouter_api_key, openrouter_model
        call_args = (None, model)
        call_kwargs = {"openrouter_api_key": api_key, "openrouter_model": model}
    else:
        reviewer_provider = "gemini"
        api_key, model = gemini_api_key, gemini_model
        call_args = (api_key, model)
        call_kwargs = {"openrouter_api_key": None}

    if not api_key:
        return _unavailable("independent_review_provider_not_configured")

    try:
        review = assess_candidate(
            bars, clean_zone, *call_args, **call_kwargs
        )
    except Exception as exc:
        return _unavailable(f"{reviewer_provider}: {str(exc)[:300]}")

    actual_provider = str(review.get("vision_provider", "")).lower()
    actual_model = str(review.get("vision_model", "")).strip()
    detector_model = str(zone.get("detector_model", "")).strip()
    if actual_provider != reviewer_provider or actual_provider == detector_provider:
        return _unavailable("review_provider_was_not_independent")
    if detector_model and actual_model and actual_model == detector_model:
        return _unavailable("review_model_matches_detector_model")

    review["review_fallback_reason"] = ""
    review["review_route"] = "independent_" + reviewer_provider
    review["detector_provider"] = detector_provider
    review["detector_model"] = detector_model or "unknown"
    review["review_independent"] = True
    return review


def unavailable_review(reason):
    """Build a fail-closed review result without making another provider request."""
    return _unavailable(reason)


def _unavailable(reason):
    return {
        "departure": "uncertain",
        "approach": "uncertain",
        "zone_readability": "unclear",
        "vision_provider": "unavailable",
        "vision_model": "unknown",
        "review_fallback_reason": "",
        "review_route": "unavailable",
        "review_independent": False,
        "confidence": 0.0,
        "evidence": "",
        "unknown_reason": reason,
        "error": reason,
    }
