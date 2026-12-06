import unittest

from report_diff.gemini_review import _validate_review


class GeminiReviewTests(unittest.TestCase):
    def test_accepts_complete_advisory_triage(self):
        response = {
            "overall_summary": "One numeric discrepancy merits review.",
            "triage": [
                {
                    "id": 1,
                    "impact_area": "financial",
                    "rationale": "The reported balance differs from the computed balance.",
                    "reviewer_action": "Reconcile the closing balance with the ledger.",
                }
            ],
        }

        self.assertEqual(_validate_review(response, {1}), response)

    def test_rejects_unknown_impact_area(self):
        response = {
            "overall_summary": "Review the finding.",
            "triage": [
                {
                    "id": 1,
                    "impact_area": "likely_regression",
                    "rationale": "The available evidence is insufficient.",
                    "reviewer_action": "Compare the report with the approved source.",
                }
            ],
        }

        with self.assertRaisesRegex(ValueError, "invalid impact area"):
            _validate_review(response, {1})


if __name__ == "__main__":
    unittest.main()
