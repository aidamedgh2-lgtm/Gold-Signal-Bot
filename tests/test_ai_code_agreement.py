import unittest

from services.ai_code_agreement import compare_ai_code_assessments
from services.ai_feedback_ledger import build_agreement_feedback_report


class AgreementTests(unittest.TestCase):
    def setUp(self):
        self.criteria = {
            "departure": 2, "risk_reward": 2, "multi_timeframe": 2,
            "visits": 1, "duration": 1, "approach": 1,
        }
        self.code = {"status": "eligible", "score": 10, "criteria": dict(self.criteria)}
        self.ai = {"status": "complete", "score": 8, "criteria": dict(self.criteria)}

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

    def test_non_complete_ai_status_never_awards_bonus(self):
        ai = dict(self.ai, status="unknown")
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["consensus_bonus"], 0)

    def test_feedback_report_aggregates_recurring_criteria(self):
        rows = [{
            "checkpoint": 2, "time_utc": "2026-12-05T10:00:00Z", "tf": "H4",
            "ai_code_agreement": {
                "status": "DISAGREEMENT",
                "differences": [{
                    "criterion": "approach", "ai_result": 1, "code_result": 0,
                    "where": "criteria.approach", "why": "Different visual reading",
                    "resolution": "Review chart segment",
                }],
            },
        }]
        report = build_agreement_feedback_report(rows)
        self.assertEqual(report["disagreements_by_criterion"]["approach"], 1)
        self.assertFalse(report["learning_policy"]["automatically_changes_model_or_prompts"])


if __name__ == "__main__":
    unittest.main()
