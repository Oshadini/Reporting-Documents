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
            ["Optional Gemini triage"],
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
            ["Optional Gemini triage"],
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
            ["Optional Gemini triage", "Deterministic comparison"],
        )

        category_filter = next(
            widget
            for widget in app.multiselect
            if widget.label == "Filter gap categories"
        )
        category_filter.set_value(["Header/Footer"]).run()

        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 2)
        findings_dataframe = next(
            dataframe
            for dataframe in app.dataframe
            if "category" in dataframe.value.columns
        )
        self.assertEqual(
            set(findings_dataframe.value["category"]),
            {"Header/Footer"},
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
