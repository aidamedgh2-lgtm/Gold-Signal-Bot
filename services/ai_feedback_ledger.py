"""Auditable, human-reviewed feedback for improving strategy analysis."""
from __future__ import annotations
from collections import Counter

GUIDANCE = {
    "departure": "Recheck the complete multi-candle base and departure angle against the PDF; sideways and uncertain candidates remain rejected.",
    "risk_reward": "Recompute entry, stop, first opposing destination and net R:R; keep missing costs or targets unresolved.",
    "multi_timeframe": "Verify actual price-area overlap in the required higher-to-lower timeframe hierarchy; trend agreement alone is insufficient.",
    "visits": "Count distinct returns and merge consecutive touches within one continuous interaction.",
    "duration": "Count only D1/H4 candles touching the zone; preserve unknown when data conflicts or is incomplete.",
    "approach": "Review the complete pre-touch return visually against the PDF's 7/8 analogy; do not replace it with ATR or an invented threshold.",
}

def build_agreement_feedback_report(records, min_repeats=2):
    comparisons = [row.get("ai_code_agreement") for row in records
                   if isinstance(row.get("ai_code_agreement"), dict)]
    counts = Counter(item.get("status", "UNKNOWN") for item in comparisons)
    by_criterion, examples, missing = Counter(), [], Counter()
    for row in records:
        item = row.get("ai_code_agreement")
        if not isinstance(item, dict):
            continue
        if item.get("status") == "NOT_COMPARABLE":
            missing[item.get("reason", "unspecified")] += 1
        for diff in item.get("differences", []):
            criterion = diff.get("criterion")
            if criterion and criterion != "all":
                by_criterion[criterion] += 1
                examples.append({
                    "checkpoint": row.get("checkpoint"), "time_utc": row.get("time_utc"),
                    "timeframe": row.get("tf"), "criterion": criterion,
                    "ai_result": diff.get("ai_result"), "code_result": diff.get("code_result"),
                    "where": diff.get("where"), "ai_evidence": diff.get("ai_evidence"),
                    "why": diff.get("why"), "resolution": diff.get("resolution"),
                })
    recurring = [{
        "criterion": key, "disagreement_count": value,
        "review_guidance": GUIDANCE.get(key, "Inspect source evidence and the strategy reference."),
        "approval_gate": "Require source-backed review and regression tests.",
    } for key, value in by_criterion.most_common() if value >= min_repeats]
    missing_count = missing.get("AI_OR_CODE_CRITERIA_MISSING", 0)
    assessments_ready = bool(comparisons) and missing_count == 0
    return {
        "schema_version": 2, "comparison_count": len(comparisons),
        "status_counts": dict(counts), "not_comparable_reasons": dict(missing),
        "disagreements_by_criterion": dict(by_criterion),
        "recurring_review_targets": recurring, "review_cases": examples,
        "pipeline_readiness": {
            "independent_six_criterion_ai_assessment_available": assessments_ready,
            "missing_ai_or_code_assessments": missing_count,
            "action": (
                "No comparable six-criterion assessments exist yet; collect valid AI and code assessments before interpreting agreement rates."
                if not comparisons else
                "Implement and validate independent AI assessment for all six criteria before interpreting agreement rates."
                if missing_count else
                "Continue reviewing evidence quality for comparable cases."
            ),
        },
        "improvement_cycle": [
            "Collect disagreements and unknowns with chart and timeframe evidence.",
            "Group recurring failures and inspect representative cases.",
            "Approve only corrections grounded in the supplied PDF reference.",
            "Add regression tests for corrected cases and preserve prior expected cases.",
            "Run the same historical replay and a separate holdout period; compare false positives, false negatives, unknowns and runtime/quota.",
            "Adopt changes only if rule fidelity is preserved and holdout results improve.",
        ],
        "learning_policy": {
            "mode": "human_reviewed_feedback", "automatically_changes_model_or_prompts": False,
            "automatically_changes_ai_or_code_scores": False, "fine_tuning_performed": False,
        },
        "limitations": [
            "This is feedback evidence, not fine-tuning or automatic model training.",
            "Agreement is not proof of correctness; both evaluators can share an error.",
            "No valid agreement rate exists while independent AI assessments are missing.",
        ],
    }
