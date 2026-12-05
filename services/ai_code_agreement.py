"""Independent comparison of AI strategy assessment against deterministic code output."""
from __future__ import annotations

CRITERIA = (
    "departure",
    "risk_reward",
    "multi_timeframe",
    "visits",
    "duration",
    "approach",
)


def compare_ai_code_assessments(ai_assessment, code_evaluation):
    """Award a consensus bonus only when both assess all six criteria identically.

    The bonus is separate from the six-criterion score: score remains /10 and
    consensus_bonus is either 1 or 0. Unknown/missing values never count as agreement.
    """
    code_criteria = (code_evaluation or {}).get("criteria")
    ai_criteria = (ai_assessment or {}).get("criteria")
    if not isinstance(ai_criteria, dict) or not isinstance(code_criteria, dict):
        return {
            "status": "NOT_COMPARABLE",
            "consensus_bonus": 0,
            "combined_score": (code_evaluation or {}).get("score"),
            "reason": "AI_OR_CODE_CRITERIA_MISSING",
            "differences": [{
                "criterion": "all",
                "ai_result": ai_criteria,
                "code_result": code_criteria,
                "where": "structured six-criterion assessment",
                "why": "One side did not provide a complete criteria object.",
                "resolution": "Obtain a complete assessment from both sides; do not infer missing values.",
            }],
        }

    differences = []
    compared = []
    for criterion in CRITERIA:
        ai_value = ai_criteria.get(criterion)
        code_value = code_criteria.get(criterion)
        if ai_value is None or code_value is None:
            differences.append({
                "criterion": criterion,
                "ai_result": ai_value,
                "code_result": code_value,
                "where": f"criteria.{criterion}",
                "why": "Criterion is missing or unresolved on at least one side.",
                "resolution": "Supply the missing evidence and reassess this criterion.",
            })
            continue
        compared.append(criterion)
        if ai_value != code_value:
            evidence = (ai_assessment or {}).get("criterion_evidence", {})
            differences.append({
                "criterion": criterion,
                "ai_result": ai_value,
                "code_result": code_value,
                "where": f"criteria.{criterion}",
                "ai_evidence": evidence.get(criterion) if isinstance(evidence, dict) else None,
                "why": "AI and deterministic evaluator assigned different criterion results.",
                "resolution": "Inspect the cited chart segment/data inputs, identify the faulty interpretation or calculation, then rerun both assessments.",
            })

    complete = len(compared) == len(CRITERIA) and not differences
    agreed = complete and (ai_assessment or {}).get("status") not in ("incomplete", "unknown")
    base_score = (code_evaluation or {}).get("score")
    return {
        "status": "AGREED" if agreed else "DISAGREEMENT" if differences else "UNRESOLVED",
        "consensus_bonus": 1 if agreed else 0,
        "base_score_out_of_10": base_score,
        "score_with_bonus": base_score + 1 if agreed and isinstance(base_score, (int, float)) else base_score,
        "score_label": (f"{base_score}/10 + 1 consensus point = {base_score + 1}/10" if agreed and isinstance(base_score, (int, float)) else (f"{base_score}/10 (no consensus bonus)" if base_score is not None else "unscored")),
        "criteria_compared": compared,
        "differences": differences,
        "reason": "ALL_SIX_CRITERIA_MATCH" if agreed else "ONE_OR_MORE_CRITERIA_DIFFER_OR_ARE_UNKNOWN",
    }
