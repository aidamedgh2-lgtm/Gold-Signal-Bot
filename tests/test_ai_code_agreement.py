import unittest

from services.ai_code_agreement import compare_ai_code_assessments
from services.ai_feedback_ledger import build_agreement_feedback_report


class AgreementTests(unittest.TestCase):
    def setUp(self):
        self.criteria = {
            "departure": 2, "risk_reward": 2, "multi_timeframe": 2,
            "visits": 1, "duration": 1, "approach": 1,
        }
        self.code = {"status": "eligible", "score": 10, "criteria": {
            "departure": 2, "rr": 2, "mtf": 2, "visits": 1, "duration": 1, "approach": 1,
        }}
        self.ai = {"status": "complete", "independent": True, "score": 8,
                   "criteria": dict(self.criteria)}

    def test_all_six_matching_awards_one_point_out_of_eleven(self):
        result = compare_ai_code_assessments(self.ai, self.code)
        self.assertEqual(result["status"], "AGREED")
        self.assertEqual(result["consensus_bonus"], 1)
        self.assertEqual(result["combined_score_out_of_11"], 11)
        self.assertEqual(result["ai_score_out_of_10"], 8)
        self.assertEqual(result["code_score_out_of_10"], 10)

    def test_disagreement_has_diagnostics_and_no_bonus(self):
        ai = dict(self.ai, criteria=dict(self.criteria, approach=0))
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["status"], "DISAGREEMENT")
        self.assertEqual(result["consensus_bonus"], 0)
        self.assertEqual(result["differences"][0]["criterion"], "approach")
        for key in ("where", "why", "resolution"):
            self.assertIn(key, result["differences"][0])

    def test_missing_ai_assessment_is_not_comparable(self):
        result = compare_ai_code_assessments(None, self.code)
        self.assertEqual(result["status"], "NOT_COMPARABLE")
        self.assertEqual(result["consensus_bonus"], 0)

    def test_unknown_criterion_never_awards_bonus(self):
        ai = dict(self.ai, criteria=dict(self.criteria, duration=None))
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["consensus_bonus"], 0)

    def test_partial_criteria_are_compared_without_guessing_unknown_values(self):
        ai = dict(self.ai, status="partial", criteria=dict(
            self.criteria, risk_reward=None, multi_timeframe=None, duration=None,
        ))
        code = {"status": "partial", "partial_criteria": {
            "departure": 2, "rr": None, "mtf": None,
            "visits": 1, "duration": None, "approach": 1,
        }}
        result = compare_ai_code_assessments(ai, code)
        self.assertEqual(result["status"], "PARTIAL_COMPARISON")
        self.assertEqual(result["criteria_compared"], ["departure", "visits", "approach"])
        self.assertEqual(
            [item["criterion"] for item in result["unknown_criteria"]],
            ["risk_reward", "multi_timeframe", "duration"],
        )
        self.assertEqual(result["differences"], [])
        self.assertEqual(result["consensus_bonus"], 0)

    def test_resolved_partial_mismatch_is_reported_without_scoring_unknowns(self):
        ai = dict(self.ai, status="partial", criteria=dict(self.criteria, duration=None))
        code = {"partial_criteria": {
            "departure": 1, "rr": None, "mtf": None,
            "visits": 1, "duration": None, "approach": 1,
        }}
        result = compare_ai_code_assessments(ai, code)
        self.assertEqual(result["status"], "DISAGREEMENT")
        self.assertEqual(result["differences"][0]["criterion"], "departure")
        self.assertEqual(result["consensus_bonus"], 0)
        self.assertEqual(len(result["unknown_criteria"]), 3)

    def test_final_canonical_code_criteria_are_supported(self):
        result = compare_ai_code_assessments(self.ai, {
            "status": "monitor", "score": 8,
            "criteria": dict(self.criteria),
        })
        self.assertEqual(result["status"], "AGREED")
        self.assertEqual(len(result["criteria_compared"]), 6)

    def test_non_independent_six_criterion_match_does_not_award_consensus_bonus(self):
        ai = dict(self.ai, independent=False)
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["status"], "MATCH_NON_INDEPENDENT")
        self.assertEqual(result["consensus_bonus"], 0)
        self.assertFalse(result["independent_comparison"])

    def test_non_complete_ai_status_never_awards_bonus(self):
        ai = dict(self.ai, status="unknown")
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["consensus_bonus"], 0)

    def test_feedback_report_finds_recurring_criterion(self):
        rows = []
        for checkpoint in (2, 3):
            rows.append({
                "checkpoint": checkpoint, "tf": "H4",
                "ai_code_agreement": {"status": "DISAGREEMENT", "differences": [{
                    "criterion": "approach", "ai_result": 1, "code_result": 0,
                    "where": "criteria.approach", "why": "Different visual reading",
                    "resolution": "Review chart segment",
                }]},
            })
        report = build_agreement_feedback_report(rows)
        self.assertEqual(report["disagreements_by_criterion"]["approach"], 2)
        self.assertEqual(report["recurring_review_targets"][0]["criterion"], "approach")
        self.assertFalse(report["learning_policy"]["automatically_changes_model_or_prompts"])
        self.assertFalse(report["learning_policy"]["fine_tuning_performed"])

    def test_missing_independent_assessment_is_reported(self):
        report = build_agreement_feedback_report([{"ai_code_agreement": {
            "status": "NOT_COMPARABLE", "reason": "AI_OR_CODE_CRITERIA_MISSING",
        }}])
        self.assertFalse(report["pipeline_readiness"]["independent_six_criterion_ai_assessment_available"])
        self.assertEqual(report["pipeline_readiness"]["missing_ai_or_code_assessments"], 1)

    def test_single_occurrence_is_not_recurring(self):
        report = build_agreement_feedback_report([{"ai_code_agreement": {
            "status": "DISAGREEMENT",
            "differences": [{"criterion": "visits", "ai_result": 2, "code_result": 1}],
        }}])
        self.assertEqual(report["recurring_review_targets"], [])


if __name__ == "__main__":
    unittest.main()
