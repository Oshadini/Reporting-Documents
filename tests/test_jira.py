import unittest
from unittest.mock import Mock, patch

from report_diff.jira import (
    MAX_REQUIREMENT_CHARS,
    JiraIntegrationError,
    fetch_jira_issue,
)


def response(payload, status_code=200):
    result = Mock()
    result.status_code = status_code
    result.json.return_value = payload
    return result


class JiraIntegrationTests(unittest.TestCase):
    def test_fetches_description_and_acceptance_criteria(self):
        field_response = response(
            [
                {"id": "customfield_10001", "name": "Acceptance Criteria"},
                {"id": "customfield_10002", "name": "Story points"},
            ]
        )
        issue_response = response(
            {
                "fields": {
                    "summary": "Add statement footer",
                    "description": {
                        "type": "doc",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "Add the notice."}],
                            }
                        ],
                    },
                    "issuetype": {"name": "Story"},
                    "status": {"name": "In Progress"},
                    "customfield_10001": {
                        "type": "doc",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [
                                    {"type": "text", "text": "The notice is present."}
                                ],
                            }
                        ],
                    },
                }
            }
        )

        with patch(
            "report_diff.jira.requests.get",
            side_effect=[field_response, issue_response],
        ) as get:
            issue = fetch_jira_issue(
                "https://example.atlassian.net",
                "reviewer@example.com",
                "secret-token",
                "https://example.atlassian.net/browse/PROJ-123",
            )

        self.assertEqual(issue["key"], "PROJ-123")
        self.assertEqual(issue["issue_type"], "Story")
        self.assertEqual(issue["status"], "In Progress")
        self.assertIn("Add the notice.", issue["requirements"])
        self.assertIn("The notice is present.", issue["requirements"])
        self.assertEqual(issue["requirement_fields"], ["Acceptance Criteria"])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["fields"],
            "summary,description,issuetype,status,labels,components,project,customfield_10001",
        )

    def test_rejects_issue_url_outside_configured_site(self):
        with self.assertRaisesRegex(JiraIntegrationError, "configured Jira Cloud site"):
            fetch_jira_issue(
                "https://example.atlassian.net",
                "reviewer@example.com",
                "secret-token",
                "https://other.atlassian.net/browse/PROJ-123",
            )

    def test_rejects_non_cloud_base_url(self):
        with self.assertRaisesRegex(JiraIntegrationError, "Jira Cloud"):
            fetch_jira_issue(
                "http://example.atlassian.net",
                "reviewer@example.com",
                "secret-token",
                "PROJ-123",
            )

    def test_reports_authentication_failure_without_exposing_credentials(self):
        with patch("report_diff.jira.requests.get", return_value=response({}, 401)):
            with self.assertRaisesRegex(JiraIntegrationError, "authentication failed"):
                fetch_jira_issue(
                    "https://example.atlassian.net",
                    "reviewer@example.com",
                    "secret-token",
                    "PROJ-123",
                )

    def test_truncates_requirement_context_to_the_configured_limit(self):
        field_response = response([])
        issue_response = response(
            {
                "fields": {
                    "summary": "Long requirement",
                    "description": "x" * (MAX_REQUIREMENT_CHARS + 10),
                }
            }
        )

        with patch(
            "report_diff.jira.requests.get",
            side_effect=[field_response, issue_response],
        ):
            issue = fetch_jira_issue(
                "https://example.atlassian.net",
                "reviewer@example.com",
                "secret-token",
                "PROJ-123",
            )

        self.assertTrue(issue["requirements_truncated"])
        self.assertEqual(len(issue["requirements"]), MAX_REQUIREMENT_CHARS)


if __name__ == "__main__":
    unittest.main()
