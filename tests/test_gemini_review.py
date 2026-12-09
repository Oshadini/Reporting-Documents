import json
import os
import unittest
from unittest.mock import Mock, patch

from google.genai.errors import APIError

from report_diff.gemini_review import (
    DEFAULT_FALLBACK_MODEL,
    _generate_content_with_fallback,
    _validate_requirement_review,
    _validate_review,
    review_findings_against_requirements,
)


class GeminiReviewTests(unittest.TestCase):
    def test_503_retries_once_with_free_tier_fallback_model(self):
        response = Mock()
        client = Mock()
        client.models.generate_content.side_effect = [
            APIError(
                503,
                {
                    "error": {
                        "code": 503,
                        "message": "Temporary high demand.",
                        "status": "UNAVAILABLE",
                    }
                },
            ),
            response,
        ]
        config = object()

        with patch.dict(os.environ, clear=True):
            result = _generate_content_with_fallback(
                client, "primary-model", "prompt", config
            )

        self.assertIs(result, response)
        self.assertEqual(
            [
                call.kwargs["model"]
                for call in client.models.generate_content.call_args_list
            ],
            ["primary-model", DEFAULT_FALLBACK_MODEL],
        )
        self.assertEqual(
            client.models.generate_content.call_args_list[1].kwargs["contents"],
            "prompt",
        )

    def test_non_503_error_is_not_retried_on_fallback_model(self):
        error = APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        client = Mock()
        client.models.generate_content.side_effect = error

        with self.assertRaises(APIError) as raised:
            _generate_content_with_fallback(
                client, "primary-model", "prompt", object()
            )

        self.assertIs(raised.exception, error)
        client.models.generate_content.assert_called_once()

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

    def test_accepts_jira_requirement_assessment_outcomes(self):
        response = {
            "overall_summary": "One change is required by Jira; one remains unclear.",
            "triage": [
                {
                    "id": 1,
                    "outcome": "expected_by_requirement",
                    "rationale": "The candidate includes the required notice.",
                    "requirement_evidence": "Acceptance Criteria requires the notice.",
                    "reviewer_action": "Confirm the notice text with the product owner.",
                },
                {
                    "id": 2,
                    "outcome": "not_specified_or_unclear",
                    "rationale": "Jira does not address the changed layout.",
                    "requirement_evidence": "No matching Jira requirement was found.",
                    "reviewer_action": "Confirm whether the layout change was approved.",
                },
            ],
        }

        self.assertEqual(_validate_requirement_review(response, {1, 2}), response)

    def test_rejects_jira_outcome_that_claims_a_gap_without_supported_category(self):
        response = {
            "overall_summary": "Review the finding.",
            "triage": [
                {
                    "id": 1,
                    "outcome": "gap",
                    "rationale": "The report differs.",
                    "requirement_evidence": "No explicit requirement.",
                    "reviewer_action": "Review the source.",
                }
            ],
        }

        with self.assertRaisesRegex(ValueError, "invalid Jira outcome"):
            _validate_requirement_review(response, {1})

    def test_jira_assessment_uses_redacted_requirements_and_finding_evidence(self):
        response = {
            "overall_summary": "The removed data field is an explicitly valid gap.",
            "triage": [
                {
                    "id": 1,
                    "outcome": "expected_by_requirement",
                    "rationale": (
                        "Jira explicitly classifies removal of a data field as a valid gap."
                    ),
                    "requirement_evidence": (
                        "Removal of a data field/row is explicitly defined as a valid gap."
                    ),
                    "reviewer_action": "Verify whether the disclosure note removal was intentional.",
                }
            ],
        }
        client = Mock()
        client.models.generate_content.return_value.text = json.dumps(response)

        with patch("google.genai.Client", return_value=client):
            assessment = review_findings_against_requirements(
                [
                    {
                        "category": "Content",
                        "severity": "Medium",
                        "title": "Insurance disclosure note removed",
                        "before": "Insurance disclosure note: Account ID 123456789012",
                        "after": "",
                    }
                ],
                (
                    "Missing, added, or duplicated data rows or columns are valid gaps. "
                    "Removal of a data field/row is explicitly defined as a valid gap. "
                    "Customer phone 555-123-4567."
                ),
                "PROJ-123",
                "test-key",
            )

        self.assertEqual(assessment, response)
        request = client.models.generate_content.call_args.kwargs
        prompt = request["contents"]
        self.assertEqual(request["config"].temperature, 0.0)
        self.assertEqual(request["config"].seed, 0)
        self.assertIn(
            "Removal of a data field/row is explicitly defined as a valid gap.",
            prompt,
        )
        self.assertIn(
            "Do not override that explicit rule solely because removed content is an "
            "insurance disclosure",
            prompt,
        )
        self.assertNotIn("123456789012", prompt)
        self.assertNotIn("555-123-4567", prompt)


if __name__ == "__main__":
    unittest.main()
