"""Criterion-level comparison of independent AI assessment and code evidence."""
from __future__ import annotations

CRITERIA = (
    "departure", "risk_reward", "multi_timeframe",
    "visits", "duration", "approach",
)
_CODE_KEYS = {"risk_reward": "rr", "multi_timeframe": "mtf"}


def _criteria_from(source):
    if not isinstance(source, dict):
        return None
    criteria = source.get("criteria")
    if not isinstance(criteria, dict):
        criteria = source.get("partial_criteria")
    return criteria if isinstance(criteria, dict) else None


def compare_ai_code_assessments(ai_assessment, code_evaluation):
    """Compare every criterion with evidence on both sides; null remains unknown."""
    ai_criteria = _criteria_from(ai_assessment)
    code_criteria = _criteria_from(code_evaluation)
    base_score = (code_evaluation or {}).get("score") if isinstance(code_evaluation, dict) else None
    ai_score = (ai_assessment or {}).get("score") if isinstance(ai_assessment, dict) else None
    if ai_criteria is None or code_criteria is None:
        return {
            "status": "NOT_COMPARABLE", "consensus_bonus": 0,
            "base_score_out_of_10": base_score, "code_score_out_of_10": base_score,
            "ai_score_out_of_10": ai_score, "score_with_bonus": base_score,
            "combined_score_out_of_11": None, "criteria_compared": [],
            "unknown_criteria": list(CRITERIA),
            "reason": "AI_OR_CODE_CRITERIA_MISSING",
            "differences": [{
                "criterion": "all", "ai_result": ai_criteria,
                "code_result": code_criteria,
                "where": "structured six-criterion assessment",
                "why": "One side did not provide a criteria or partial_criteria object.",
                "resolution": "Obtain both criterion dictionaries; do not infer missing values.",
            }],
            "independent_comparison": (ai_assessment or {}).get("independent") is True
                if isinstance(ai_assessment, dict) else False,
        }

    differences, compared, unknown = [], [], []
    evidence = (ai_assessment or {}).get("criterion_evidence", {})
    unknown_reasons = (ai_assessment or {}).get("criterion_unknown_reason", {})
    for criterion in CRITERIA:
        ai_value = ai_criteria.get(criterion)
        code_key = criterion if criterion in code_criteria else _CODE_KEYS.get(criterion, criterion)
        code_value = code_criteria.get(code_key)
        if ai_value is None or code_value is None:
            unknown.append({
                "criterion": criterion, "ai_result": ai_value,
                "code_result": code_value,
                "ai_unknown_reason": unknown_reasons.get(criterion) if isinstance(unknown_reasons, dict) else None,
                "why": "Criterion remains unresolved on at least one side; no points are inferred.",
            })
            continue
        compared.append(criterion)
        if ai_value != code_value:
            differences.append({
                "criterion": criterion, "ai_result": ai_value,
                "code_result": code_value, "where": f"criteria.{criterion}",
                "ai_evidence": evidence.get(criterion) if isinstance(evidence, dict) else None,
                "why": "AI and deterministic evaluator assigned different criterion results.",
                "resolution": "Inspect the chart segment and raw inputs, identify the faulty interpretation or calculation, then rerun both independently.",
            })

    all_six_resolved = len(compared) == len(CRITERIA) and not unknown
    ai_complete = (ai_assessment or {}).get("status") == "complete"
    independent = (ai_assessment or {}).get("independent") is True
    code_status = (code_evaluation or {}).get("status")
    agreed = (
        all_six_resolved and not differences and ai_complete and independent
        and code_status in ("eligible", "monitor", "reject")
    )
    non_independent_match = all_six_resolved and not differences and ai_complete and not independent
    if differences:
        status = "DISAGREEMENT"
    elif agreed:
        status = "AGREED"
    elif non_independent_match:
        status = "MATCH_NON_INDEPENDENT"
    elif compared:
        status = "PARTIAL_COMPARISON"
    else:
        status = "UNRESOLVED"

    bonus_score = base_score + 1 if agreed and isinstance(base_score, (int, float)) else base_score
    return {
        "status": status,
        "consensus_bonus": 1 if agreed else 0,
        "base_score_out_of_10": base_score,
        "code_score_out_of_10": base_score,
        "ai_score_out_of_10": ai_score,
        "score_with_bonus": bonus_score,
        "combined_score_out_of_11": bonus_score if agreed else None,
        "score_label": (
            f"{base_score}/10 + 1 consensus point = {base_score + 1}/10"
            if agreed and isinstance(base_score, (int, float))
            else f"{base_score}/10 (no consensus bonus)" if base_score is not None else "unscored"
        ),
        "criteria_compared": compared,
        "unknown_criteria": unknown,
        "differences": differences,
        "independent_comparison": independent,
        "reason": (
            "ALL_SIX_CRITERIA_MATCH" if agreed else
            "ALL_SIX_MATCH_BUT_AI_REVIEW_IS_NOT_INDEPENDENT" if non_independent_match else
            "ONE_OR_MORE_CRITERIA_DIFFER" if differences else
            "SOME_CRITERIA_REMAIN_UNKNOWN" if unknown else
            "NO_RESOLVED_CRITERIA_TO_COMPARE"
        ),
    }
