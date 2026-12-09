import os
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from streamlit.testing.v1 import AppTest


def make_pdf(lines):
    document = fitz.open()
    page = document.new_page()
    for index, line in enumerate(lines):
        page.insert_text((72, 72 + index * 20), line)
    return document.tobytes()


class StreamlitAppTests(unittest.TestCase):
    def setUp(self):
        self.demo_pdfs = {
            "Before.pdf": make_pdf(["Sample report", "Version A", "Member FDIC"]),
            "After.pdf": make_pdf(["Sample report", "Version B"]),
        }
        original_read_bytes = Path.read_bytes

        def read_demo_pdf(path):
            if path.parent.name == "demo_pdfs" and path.name in self.demo_pdfs:
                return self.demo_pdfs[path.name]
            return original_read_bytes(path)

        patcher = patch.object(Path, "read_bytes", read_demo_pdf)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_jira_requirements_page_is_available_without_changing_main_comparison(self):
        app_path = Path(__file__).parents[1] / "app.py"
        app = AppTest.from_file(str(app_path), default_timeout=30).run()
        self.assertFalse(app.exception)
        self.assertTrue(
            any(
                element.value == "Configure Jira requirements"
                for element in app.page_link
            )
        )

        app.switch_page("app_pages/jira_requirements.py").run()

        self.assertFalse(app.exception)
        self.assertIn("Jira requirements", [header.value for header in app.title])
        self.assertTrue(app.warning)
        self.assertTrue(
            any(
                element.value == "Back to PDF comparison"
                for element in app.page_link
            )
        )

    def test_jira_page_loads_and_displays_issue_requirements(self):
        app_path = Path(__file__).parents[1] / "app.py"
        issue = {
            "key": "PROJ-123",
            "url": "https://example.atlassian.net/browse/PROJ-123",
            "summary": "Include the required notice",
            "issue_type": "Story",
            "status": "In Progress",
            "requirement_fields": ["Acceptance Criteria"],
            "requirement_fields_truncated": False,
            "requirements": "Acceptance criteria: include the required notice.",
            "requirements_truncated": False,
        }
        with (
            patch.dict(
                os.environ,
                {
                    "JIRA_BASE_URL": "https://example.atlassian.net",
                    "JIRA_EMAIL": "reviewer@example.com",
                    "JIRA_API_TOKEN": "test-token",
                },
            ),
            patch(
                "report_diff.jira.fetch_jira_issue",
                return_value=issue,
            ) as fetch_issue,
        ):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            app.switch_page("app_pages/jira_requirements.py").run()
            app.text_input(key="jira_issue_input").set_value("PROJ-123")
            app.form_submit_button[0].click().run()

        self.assertFalse(app.exception)
        fetch_issue.assert_called_once()
        self.assertEqual(app.session_state["jira_issue"]["key"], "PROJ-123")
        self.assertTrue(
            any(
                item.value == "Acceptance criteria: include the required notice."
                for item in app.text
            )
        )

    def test_comparison_uses_loaded_jira_requirements_for_advisory_assessment(self):
        app_path = Path(__file__).parents[1] / "app.py"
        issue = {
            "key": "PROJ-123",
            "url": "https://example.atlassian.net/browse/PROJ-123",
            "summary": "Include the required notice",
            "requirements": "Acceptance criteria: include the required notice.",
        }
        review = {
            "overall_summary": "The notice is expected by Jira.",
            "triage": [
                {
                    "id": 1,
                    "outcome": "expected_by_requirement",
                    "rationale": "The candidate includes the required notice.",
                    "requirement_evidence": "Acceptance criteria requires the notice.",
                    "reviewer_action": "Verify the notice with the story owner.",
                }
            ],
        }
        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch(
                "report_diff.gemini_review.review_findings",
                return_value={
                    "overall_summary": "Review the findings.",
                    "triage": [],
                },
            ),
            patch(
                "report_diff.gemini_review.review_findings_against_requirements",
                return_value=review,
            ) as jira_review,
        ):
            app = AppTest.from_file(str(app_path), default_timeout=30)
            app.session_state["jira_issue"] = issue
            app.run()
            next(
                button
                for button in app.button
                if button.label == "Compare built-in demo pair"
            ).click().run()

        self.assertFalse(app.exception)
        jira_review.assert_called_once()
        self.assertEqual(
            app.session_state["comparison_result"]["jira_issue_key"], "PROJ-123"
        )
        self.assertTrue(
            any(header.value == "Jira requirement assessment" for header in app.subheader)
        )
        self.assertTrue(
            any(
                item.value == "The notice is expected by Jira."
                for item in app.markdown
            )
        )

    def test_jira_page_displays_per_finding_assessment_results(self):
        app_path = Path(__file__).parents[1] / "app_pages" / "jira_requirements.py"
        issue = {
            "key": "PROJ-123",
            "url": "https://example.atlassian.net/browse/PROJ-123",
            "summary": "Include the required notice",
            "issue_type": "Story",
            "status": "In Progress",
            "requirement_fields": ["Acceptance Criteria"],
            "requirement_fields_truncated": False,
            "requirements": "Acceptance criteria: include the required notice.",
            "requirements_truncated": False,
        }
        review = {
            "overall_summary": "One finding is expected by Jira.",
            "triage": [
                {
                    "id": 1,
                    "outcome": "expected_by_requirement",
                    "rationale": "The candidate includes the required notice.",
                    "requirement_evidence": "Acceptance criteria requires the notice.",
                    "reviewer_action": "Verify the notice with the story owner.",
                }
            ],
        }
        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch(
                "streamlit.page_link",
                return_value=None,
            ),
            patch(
                "report_diff.gemini_review.review_findings_against_requirements",
                return_value=review,
            ) as jira_review,
        ):
            app = AppTest.from_file(str(app_path), default_timeout=30)
            app.session_state["jira_issue"] = issue
            app.session_state["comparison_result"] = {
                "before_name": "before.pdf",
                "after_name": "after.pdf",
                "findings": [
                    {
                        "title": "Required notice added",
                        "category": "Content",
                        "severity": "Medium",
                    }
                ],
            }
            app.run()
            next(
                button
                for button in app.button
                if button.label == "Assess current comparison against Jira"
            ).click().run()

        self.assertFalse(app.exception)
        jira_review.assert_called_once()
        self.assertTrue(
            any(header.value == "Jira assessment results" for header in app.subheader)
        )
        self.assertTrue(
            any(
                metric.label == "Valid Gaps based on Jira" and metric.value == "1"
                for metric in app.metric
            )
        )
        result_table = next(
            dataframe.value
            for dataframe in app.dataframe
            if "Requirement evidence" in dataframe.value.columns
        )
        self.assertEqual(
            result_table.iloc[0]["Finding"],
            "Required notice added",
        )
        self.assertEqual(result_table.iloc[0]["Finding ID"], 1)
        self.assertEqual(
            result_table.iloc[0]["Requirement evidence"],
            "Acceptance criteria requires the notice.",
        )

    def test_visual_pdf_review_renders_highlighted_pages(self):
        app_path = Path(__file__).parents[1] / "app.py"
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            next(
                button
                for button in app.button
                if button.label == "Compare built-in demo pair"
            ).click().run()
            next(
                button
                for button in app.button
                if button.label == "Show deterministic comparison"
            ).click().run()

            app.toggle[0].set_value(True).run()

        self.assertFalse(app.exception)
        self.assertEqual(len(app.image), 2)
        self.assertTrue(
            any(
                "matching text region(s) highlighted" in caption.value
                for caption in app.caption
            )
        )

    def test_builtin_demo_pair_uses_local_before_and_after_pdfs(self):
        app_path = Path(__file__).parents[1] / "app.py"
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            next(
                button
                for button in app.button
                if button.label == "Compare built-in demo pair"
            ).click().run()

        self.assertFalse(app.exception)
        comparison_result = app.session_state["comparison_result"]
        self.assertEqual(comparison_result["before_pdf"], self.demo_pdfs["Before.pdf"])
        self.assertEqual(comparison_result["after_pdf"], self.demo_pdfs["After.pdf"])
        self.assertEqual(comparison_result["before_name"], "Before.pdf")
        self.assertEqual(comparison_result["after_name"], "After.pdf")

    def test_existing_comparison_without_gemini_status_fields_renders(self):
        app_path = Path(__file__).parents[1] / "app.py"
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            compare_button = next(
                button
                for button in app.button
                if button.label == "Compare built-in demo pair"
            )
            compare_button.click().run()

            comparison_result = dict(app.session_state["comparison_result"])
            comparison_result.pop("gemini_error")
            comparison_result.pop("gemini_skipped")
            app.session_state["comparison_result"] = comparison_result
            app.run()

        self.assertFalse(app.exception)
        self.assertEqual(
            [header.value for header in app.subheader],
            ["AI Review"],
        )

    def test_filtering_categories_keeps_comparison_visible(self):
        app_path = Path(__file__).parents[1] / "app.py"
        review = {
            "overall_summary": "One discrepancy merits review.",
            "triage": [
                {
                    "id": 1,
                    "impact_area": "financial",
                    "rationale": "A balance differs.",
                    "reviewer_action": "Reconcile the balance.",
                }
            ],
        }
        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch(
                "report_diff.gemini_review.review_findings",
                return_value=review,
            ) as review_findings,
        ):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            compare_button = next(
                button
                for button in app.button
                if button.label == "Compare built-in demo pair"
            )
            compare_button.click().run()

        self.assertFalse(app.exception)
        review_findings.assert_called_once()
        self.assertFalse(app.checkbox)
        self.assertFalse(
            any(button.label == "Ask Gemini to triage findings" for button in app.button)
        )
        self.assertTrue(
            any(item.value == "One discrepancy merits review." for item in app.markdown)
        )
        self.assertEqual(
            [header.value for header in app.subheader],
            ["AI Review"],
        )
        show_deterministic_button = next(
            button
            for button in app.button
            if button.label == "Show deterministic comparison"
        )
        show_deterministic_button.click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 2)
        self.assertEqual(
            [header.value for header in app.subheader],
            ["AI Review", "Deterministic comparison"],
        )

        category_filter = next(
            widget
            for widget in app.multiselect
            if widget.label == "Filter gap categories"
        )
        findings_dataframe = next(
            dataframe
            for dataframe in app.dataframe
            if "category" in dataframe.value.columns
        )
        selected_category = findings_dataframe.value["category"].iloc[0]
        category_filter.set_value([selected_category]).run()

        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 2)
        findings_dataframe = next(
            dataframe
            for dataframe in app.dataframe
            if "category" in dataframe.value.columns
        )
        self.assertIn("Finding ID", findings_dataframe.value.columns)
        self.assertTrue(findings_dataframe.value["Finding ID"].is_unique)
        self.assertEqual(
            set(findings_dataframe.value["category"]),
            {selected_category},
        )
        self.assertTrue(
            any("Showing latest comparison" in item.value for item in app.caption)
        )

    def test_uploaded_pdfs_trigger_gemini_triage(self):
        app_path = Path(__file__).parents[1] / "app.py"
        review = {
            "overall_summary": "Review the uploaded difference.",
            "triage": [
                {
                    "id": 1,
                    "impact_area": "unclear",
                    "rationale": "The text differs between versions.",
                    "reviewer_action": "Verify the changed text against the source.",
                }
            ],
        }
        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch(
                "report_diff.gemini_review.review_findings",
                return_value=review,
            ) as review_findings,
        ):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            app.file_uploader(key="before").upload(
                "before.pdf",
                make_pdf(["Sample report", "Version A"]),
            ).run()
            app.file_uploader(key="after").upload(
                "after.pdf",
                make_pdf(["Sample report", "Version B"]),
            ).run()
            compare_button = next(
                button
                for button in app.button
                if button.label == "Compare uploaded PDFs"
            )
            compare_button.click().run()

        self.assertFalse(app.exception)
        review_findings.assert_called_once()
        self.assertTrue(
            any(
                item.value == "Review the uploaded difference."
                for item in app.markdown
            )
        )


if __name__ == "__main__":
    unittest.main()
