"""Independent comparison of AI strategy assessment against deterministic code output."""
from __future__ import annotations

CRITERIA = (
    "departure", "risk_reward", "multi_timeframe",
    "visits", "duration", "approach",
)


def compare_ai_code_assessments(ai_assessment, code_evaluation):
    """Compare six criteria without changing either evaluator's base score."""
    ai_criteria = (ai_assessment or {}).get("criteria")
    code_criteria = (code_evaluation or {}).get("criteria")
    if not isinstance(ai_criteria, dict) or not isinstance(code_criteria, dict):
        return {
            "status": "NOT_COMPARABLE", "consensus_bonus": 0,
            "base_score_out_of_10": (code_evaluation or {}).get("score"),
            "ai_score_out_of_10": (ai_assessment or {}).get("score"),
            "reason": "AI_OR_CODE_CRITERIA_MISSING",
            "differences": [{
                "criterion": "all", "ai_result": ai_criteria,
                "code_result": code_criteria,
                "where": "structured six-criterion assessment",
                "why": "One side did not provide a complete criteria object.",
                "resolution": "Obtain both complete assessments; do not infer missing values.",
            }],
        }

    differences, compared = [], []
    evidence = (ai_assessment or {}).get("criterion_evidence", {})
    for criterion in CRITERIA:
        ai_value = ai_criteria.get(criterion)
        code_key = {"risk_reward": "rr", "multi_timeframe": "mtf"}.get(criterion, criterion)
        code_value = code_criteria.get(code_key)
        if ai_value is None or code_value is None:
            differences.append({
                "criterion": criterion, "ai_result": ai_value,
                "code_result": code_value, "where": f"criteria.{criterion}",
                "ai_evidence": evidence.get(criterion) if isinstance(evidence, dict) else None,
                "why": "Criterion is missing or unresolved on at least one side.",
                "resolution": "Supply missing evidence and reassess this criterion.",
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

    # A complete status is mandatory; a missing/unknown status is not approval.
    agreed = (
        len(compared) == len(CRITERIA)
        and not differences
        and (ai_assessment or {}).get("status") == "complete"
        and (code_evaluation or {}).get("status") in ("eligible", "monitor", "reject")
        and (ai_assessment or {}).get("independent") is True
    )
    base_score = (code_evaluation or {}).get("score")
    ai_score = (ai_assessment or {}).get("score")
    bonus_score = base_score + 1 if agreed and isinstance(base_score, (int, float)) else base_score
    return {
        "status": (
            "AGREED" if agreed else
            "MATCH_NON_INDEPENDENT" if len(compared) == len(CRITERIA) and not differences
            and (ai_assessment or {}).get("status") == "complete" else
            "DISAGREEMENT" if differences else "UNRESOLVED"
        ),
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
        "differences": differences,
        "independent_comparison": (ai_assessment or {}).get("independent") is True,
        "reason": (
            "ALL_SIX_CRITERIA_MATCH" if agreed else
            "ALL_SIX_MATCH_BUT_AI_REVIEW_IS_NOT_INDEPENDENT"
            if len(compared) == len(CRITERIA) and not differences
            and (ai_assessment or {}).get("status") == "complete" else
            "ONE_OR_MORE_CRITERIA_DIFFER_OR_ARE_UNKNOWN"
        ),
    }
