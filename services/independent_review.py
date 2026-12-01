"""Fail-closed visual review using a provider different from the detector."""
from __future__ import annotations

from services.vision_review import assess_candidate


def assess_candidate_independently(
    bars,
    zone,
    gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite",
    openrouter_api_key=None,
    openrouter_model="nvidia/nemotron-3.5-super-vl:free",
):
    detector_provider = zone.get("detector_provider")
    clean_zone = {key: value for key, value in zone.items() if key != "detector_provider"}

    try:
        if detector_provider == "gemini" and openrouter_api_key:
            review = assess_candidate(
                bars, clean_zone, None, openrouter_model,
                openrouter_api_key=openrouter_api_key,
                openrouter_model=openrouter_model,
            )
        elif detector_provider == "openrouter" and gemini_api_key:
            review = assess_candidate(
                bars, clean_zone, gemini_api_key, gemini_model,
                openrouter_api_key=None,
            )
        else:
            return {
                "departure": "uncertain",
                "approach": "uncertain",
                "zone_readability": "unclear",
                "vision_provider": "unavailable",
                "provider_independent": False,
                "confidence": 0.0,
                "evidence": "",
                "unknown_reason": "independent_vision_provider_unavailable",
                "error": "independent_vision_provider_unavailable",
            }
    except Exception as exc:
        return {
            "departure": "uncertain",
            "approach": "uncertain",
            "zone_readability": "unclear",
            "vision_provider": "unavailable",
            "provider_independent": False,
            "confidence": 0.0,
            "evidence": "",
            "unknown_reason": "independent_reviewer_failed",
            "error": str(exc)[:500],
        }

    review_provider = review.get("vision_provider", "unknown")
    independent = review_provider in ("gemini", "openrouter") and review_provider != detector_provider
    review["provider_independent"] = independent
    if not independent:
        review["zone_readability"] = "unclear"
        review["independence_error"] = "review_provider_matches_detector_or_is_unknown"
    return review
