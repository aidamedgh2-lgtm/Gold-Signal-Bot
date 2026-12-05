"""Summarise AI/code disagreements as reviewable feedback, never as silent model training."""
from __future__ import annotations

from collections import Counter


def build_agreement_feedback_report(records):
    """Create a compact, auditable report from replay rows with comparison results."""
    comparisons = [
        row.get("ai_code_agreement")
        for row in records
        if isinstance(row.get("ai_code_agreement"), dict)
    ]
    counts = Counter(item.get("status", "UNKNOWN") for item in comparisons)
    by_criterion = Counter()
    examples = []
    for row in records:
        comparison = row.get("ai_code_agreement")
        if not isinstance(comparison, dict):
            continue
        for difference in comparison.get("differences", []):
            criterion = difference.get("criterion")
            if criterion and criterion != "all":
                by_criterion[criterion] += 1
                examples.append({
                    "checkpoint": row.get("checkpoint"),
                    "time_utc": row.get("time_utc"),
                    "timeframe": row.get("tf"),
                    "criterion": criterion,
                    "ai_result": difference.get("ai_result"),
                    "code_result": difference.get("code_result"),
                    "where": difference.get("where"),
                    "ai_evidence": difference.get("ai_evidence"),
                    "why": difference.get("why"),
                    "resolution": difference.get("resolution"),
                })
    return {
        "schema_version": 1,
        "comparison_count": len(comparisons),
        "status_counts": dict(counts),
        "disagreements_by_criterion": dict(by_criterion),
        "review_cases": examples,
        "learning_policy": {
            "mode": "human_reviewed_feedback",
            "automatically_changes_model_or_prompts": False,
            "automatically_changes_ai_or_code_scores": False,
            "next_step": "Review recurring criteria and evidence, approve a source-grounded correction, then rerun both evaluators independently.",
        },
        "limitations": [
            "No AI/code disagreement can be learned when an independent complete AI assessment is absent.",
            "This report is feedback evidence, not fine-tuning or automatic model training.",
        ],
    }
