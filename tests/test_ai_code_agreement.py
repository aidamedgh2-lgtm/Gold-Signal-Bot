import unittest

from services.ai_code_agreement import compare_ai_code_assessments


class AgreementTests(unittest.TestCase):
    def setUp(self):
        self.criteria = {
            "departure": 2, "risk_reward": 2, "multi_timeframe": 2,
            "visits": 1, "duration": 1, "approach": 1,
        }
        self.code = {"status": "eligible", "score": 9, "criteria": dict(self.criteria)}
        self.ai = {"status": "complete", "criteria": dict(self.criteria)}

    def test_all_six_matching_awards_one_bonus_point(self):
        result = compare_ai_code_assessments(self.ai, self.code)
        self.assertEqual(result["status"], "AGREED")
        self.assertEqual(result["consensus_bonus"], 1)
        self.assertEqual(result["combined_score_out_of_11"], 10)

    def test_disagreement_does_not_award_bonus_and_explains_where(self):
        ai = dict(self.ai, criteria=dict(self.criteria, approach=0))
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["status"], "DISAGREEMENT")
        self.assertEqual(result["consensus_bonus"], 0)
        self.assertEqual(result["differences"][0]["criterion"], "approach")
        self.assertIn("where", result["differences"][0])
        self.assertIn("why", result["differences"][0])
        self.assertIn("resolution", result["differences"][0])

    def test_missing_ai_assessment_is_not_agreement(self):
        result = compare_ai_code_assessments(None, self.code)
        self.assertEqual(result["status"], "NOT_COMPARABLE")
        self.assertEqual(result["consensus_bonus"], 0)

    def test_unknown_criterion_never_awards_bonus(self):
        ai = dict(self.ai, criteria=dict(self.criteria, duration=None))
        result = compare_ai_code_assessments(ai, self.code)
        self.assertEqual(result["consensus_bonus"], 0)
        self.assertEqual(result["status"], "DISAGREEMENT")


if __name__ == "__main__":
    unittest.main()
