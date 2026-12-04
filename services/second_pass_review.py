"""Second-pass visual assessment using Gemini primary and OpenRouter backup.

The second model is failover capacity, not a mandatory independent approver.
"""
from __future__ import annotations

from services.vision_review import assess_candidate


def assess_candidate_second_pass(
    bars,
    zone,
    gemini_api_key=None,
    gemini_model="gemini-3.5-flash-lite",
    openrouter_api_key=None,
    openrouter_model="openrouter/free",
):
    clean_zone = {
        key: value for key, value in zone.items()
        if key not in {"detector_provider", "detector_model"}
    }
    errors = []

    # Preserve the configured primary -> backup order. If Gemini is unavailable
    # or rate-limited, its provider circuit-breaker causes the backup to be used.
    providers = (
        ("gemini", gemini_api_key, gemini_model),
        ("openrouter", openrouter_api_key, openrouter_model),
    )
    for provider, api_key, model in providers:
        if not api_key:
            continue
        try:
            if provider == "gemini":
                review = assess_candidate(
                    bars, clean_zone, api_key, model,
                    openrouter_api_key=None,
                )
            else:
                review = assess_candidate(
                    bars, clean_zone, None, model,
                    openrouter_api_key=api_key,
                    openrouter_model=model,
                )
            review["review_fallback_reason"] = "; ".join(errors)
            review["review_route"] = "primary" if provider == "gemini" else "backup"
            return review
        except Exception as exc:
            errors.append(f"{provider}: {str(exc)[:300]}")

    error = "; ".join(errors) or "no_review_provider_configured"
    return {
        "departure": "uncertain",
        "approach": "uncertain",
        "zone_readability": "unclear",
        "vision_provider": "unavailable",
        "vision_model": "unknown",
        "review_fallback_reason": "; ".join(errors),
        "review_route": "unavailable",
        "confidence": 0.0,
        "evidence": "",
        "unknown_reason": "second_pass_review_failed",
        "error": error,
    }
