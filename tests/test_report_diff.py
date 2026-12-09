import json
import unittest
from pathlib import Path

import pymupdf as fitz

from report_diff.core import classify_template, compare_documents, extract_pdf


TEMPLATE = {
    "required_terms": ["Opening Balance", "Closing Balance", "Member FDIC"],
    "required_footer_terms": ["Member FDIC"],
    "critical_labels": ["opening_balance", "closing_balance"],
    "key_aliases": {},
    "layout_tolerance_pt": 12,
    "validation_rules": [
        {
            "name": "Closing balance equation",
            "inputs": ["opening_balance", "credits", "debits"],
            "operators": [1, 1, -1],
            "output": "closing_balance",
            "tolerance": 0.01,
        }
    ],
}


def make_pdf(lines):
    document = fitz.open()
    page = document.new_page()
    for index, line in enumerate(lines):
        page.insert_text((72, 72 + index * 20), line, fontsize=11)
    return document.tobytes()


def make_positioned_pdf(text, x):
    document = fitz.open()
    document.new_page().insert_text((x, 72), text)
    return document.tobytes()


def make_pdf_at(text, y):
    document = fitz.open()
    document.new_page().insert_text((72, y), text)
    return document.tobytes()


def make_multi_page_pdf(page_lines):
    document = fitz.open()
    for lines in page_lines:
        page = document.new_page()
        for index, line in enumerate(lines):
            page.insert_text((72, 72 + index * 20), line, fontsize=11)
    return document.tobytes()


class ReportDiffTests(unittest.TestCase):
    def test_extracts_key_values_and_page_geometry(self):
        report = extract_pdf(
            make_pdf(["Opening Balance: 100.00", "Closing Balance: 125.00"]),
            "sample.pdf",
            TEMPLATE,
        )
        self.assertEqual(report["key_values"]["opening_balance"], "100.00")
        self.assertEqual(report["page_count"], 1)
        self.assertGreater(report["pages"][0]["width"], 0)

    def test_detects_changed_balance_missing_footer_and_failed_equation(self):
        before = extract_pdf(
            make_pdf(
                [
                    "Opening Balance: 100.00",
                    "Credits: 30.00",
                    "Debits: 5.00",
                    "Closing Balance: 125.00",
                    "Member FDIC",
                ]
            ),
            "before.pdf",
            TEMPLATE,
        )
        after = extract_pdf(
            make_pdf(
                [
                    "Opening Balance: 100.00",
                    "Credits: 30.00",
                    "Debits: 5.00",
                    "Closing Balance: 124.00",
                ]
            ),
            "after.pdf",
            TEMPLATE,
        )

        findings = compare_documents(before, after, TEMPLATE)
        titles = [item["title"] for item in findings]
        self.assertTrue(any("closing balance" in title.lower() for title in titles))
        self.assertIn("Required text missing after change: Member FDIC", titles)
        self.assertIn("Closing balance equation failed", titles)

    def test_detects_page_count_change(self):
        before = extract_pdf(make_pdf(["Report"]), "before.pdf", TEMPLATE)
        two_pages = fitz.open()
        two_pages.new_page().insert_text((72, 72), "Report")
        two_pages.new_page().insert_text((72, 72), "Continued")
        after = extract_pdf(two_pages.tobytes(), "after.pdf", TEMPLATE)

        findings = compare_documents(before, after, TEMPLATE)
        page_count_findings = [
            item for item in findings if item["title"] == "Page count changed"
        ]
        self.assertEqual(len(page_count_findings), 1)
        self.assertIsNone(page_count_findings[0]["before_page"])
        self.assertEqual(page_count_findings[0]["after_page"], 2)

    def test_auto_classifier_uses_configured_fingerprints(self):
        templates = {
            "statement": {"fingerprint_terms": ["account statement", "opening balance"]},
            "generic": {"fingerprint_terms": []},
        }
        self.assertEqual(
            classify_template("Account Statement\nOpening Balance: 12.00", templates),
            ("statement", 1.0),
        )

    def test_detects_matching_text_that_moves_outside_tolerance(self):
        before = extract_pdf(make_positioned_pdf("Account Summary", 72), "before.pdf", TEMPLATE)
        after = extract_pdf(make_positioned_pdf("Account Summary", 110), "after.pdf", TEMPLATE)

        findings = compare_documents(before, after, TEMPLATE)
        self.assertTrue(
            any(item["title"] == "Matching text block moved" for item in findings)
        )

    def test_reordered_page_text_does_not_create_unchanged_line_gaps(self):
        before = extract_pdf(
            make_pdf(
                [
                    "Withdrawals",
                    "(INR)",
                    "Deposits",
                    "(INR)",
                    "Balance",
                    "(INR)",
                    "Standard Charge (INR)",
                ]
            ),
            "before.pdf",
            TEMPLATE,
        )
        after = extract_pdf(
            make_pdf(
                [
                    "Balance",
                    "(INR)",
                    "Withdrawals",
                    "(INR)",
                    "Deposits",
                    "(INR)",
                    "Standard Charge",
                    "(INR)",
                ]
            ),
            "after.pdf",
            TEMPLATE,
        )

        findings = compare_documents(before, after, TEMPLATE)

        self.assertFalse(
            any(
                item["title"] == "Report text changed"
                and (
                    item["before"] == "(INR)"
                    or item["after"] == "(INR)"
                    or item["before"] == "Standard Charge (INR)"
                )
                for item in findings
            ),
            findings,
        )

    def test_reordered_transaction_reference_numbers_are_not_key_field_changes(self):
        before = extract_pdf(
            make_pdf(
                [
                    "Transfer REF",
                    "NO:-209223188031-PRADEEP",
                    "Transfer REF",
                    "NO:-209300190136-PRADEEP",
                ]
            ),
            "before.pdf",
            TEMPLATE,
        )
        after = extract_pdf(
            make_pdf(
                [
                    "Transfer REF",
                    "NO:-209300190136-PRADEEP",
                    "Transfer REF",
                    "NO:-209223188031-PRADEEP",
                ]
            ),
            "after.pdf",
            TEMPLATE,
        )

        findings = compare_documents(before, after, TEMPLATE)

        self.assertNotIn("no", before["key_values"])
        self.assertNotIn("no", after["key_values"])
        self.assertFalse(
            any(item["title"] == "Key field changed: no" for item in findings),
            findings,
        )

    def test_identical_report_text_moved_to_another_page_is_not_a_gap(self):
        before = extract_pdf(
            make_multi_page_pdf([["I subscribe to Bank"], []]),
            "before.pdf",
            TEMPLATE,
        )
        after = extract_pdf(
            make_multi_page_pdf([[], ["I subscribe to Bank"]]),
            "after.pdf",
            TEMPLATE,
        )

        findings = compare_documents(before, after, TEMPLATE)

        self.assertFalse(
            any(
                item["title"] == "Report text changed"
                and "I subscribe to Bank" in (item["before"] + item["after"])
                for item in findings
            ),
            findings,
        )

    def test_detects_required_footer_moved_into_body(self):
        template = {
            **TEMPLATE,
            "required_terms": [],
            "required_footer_terms": ["Member FDIC"],
        }
        before = extract_pdf(make_pdf_at("Member FDIC", 760), "before.pdf", template)
        after = extract_pdf(make_pdf_at("Member FDIC", 72), "after.pdf", template)

        findings = compare_documents(before, after, template)
        self.assertTrue(
            any(
                item["title"] == "Required footer moved out of footer zone: Member FDIC"
                for item in findings
            )
        )

    def test_aligns_table_rows_by_configured_business_key(self):
        template = {
            **TEMPLATE,
            "row_key_pattern": r"^\s*(\d{4}-\d{2}-\d{2})\b",
        }
        before = extract_pdf(
            make_pdf(["2026-02-01  Fee  10.00", "2026-02-02  Credit  25.00"]),
            "before.pdf",
            template,
        )
        after = extract_pdf(
            make_pdf(["2026-02-01  Fee  12.00", "2026-02-02  Credit  25.00"]),
            "after.pdf",
            template,
        )

        findings = compare_documents(before, after, template)
        changed_rows = [
            item for item in findings if item["title"] == "Table row changed: 2026-02-01#1"
        ]
        self.assertEqual(len(changed_rows), 1)
        self.assertEqual(changed_rows[0]["category"], "Numeric/Formula")
        self.assertEqual(changed_rows[0]["before_page"], 1)
        self.assertEqual(changed_rows[0]["after_page"], 1)

    def test_all_content_findings_include_their_source_page(self):
        template = {
            **TEMPLATE,
            "row_key_pattern": r"^\s*(\d{4}-\d{2}-\d{2})\b",
        }
        before = extract_pdf(
            make_multi_page_pdf(
                [
                    ["Account statement"],
                    [
                        "Opening Balance: 100.00",
                        "Credits: 30.00",
                        "Debits: 5.00",
                        "Closing Balance: 125.00",
                        "Member FDIC",
                        "2026-02-01  Fee  10.00",
                        "Payment instructions are unchanged",
                    ],
                ]
            ),
            "before.pdf",
            template,
        )
        after = extract_pdf(
            make_multi_page_pdf(
                [
                    ["Account statement"],
                    [
                        "Opening Balance: 100.00",
                        "Credits: 30.00",
                        "Debits: 5.00",
                        "Closing Balance: 124.00",
                        "2026-02-01  Fee  12.00",
                        "Payment instructions were updated",
                    ],
                ]
            ),
            "after.pdf",
            template,
        )

        findings = compare_documents(before, after, template)
        self.assertTrue(findings)
        self.assertTrue(
            all(
                isinstance(item["before_page"], int)
                or isinstance(item["after_page"], int)
                for item in findings
            ),
            findings,
        )
        expected_page_two = {
            "Key field changed: closing balance": (2, 2),
            "Required text missing after change: Member FDIC": (2, None),
            "Closing balance equation failed": (2, 2),
            "Table row changed: 2026-02-01#1": (2, 2),
            "Report text changed": (2, 2),
        }
        for title, expected_pages in expected_page_two.items():
            with self.subTest(title=title):
                matching = [item for item in findings if item["title"] == title]
                self.assertTrue(matching, [item["title"] for item in findings])
                self.assertTrue(
                    all(
                        (item["before_page"], item["after_page"]) == expected_pages
                        for item in matching
                    ),
                    matching,
                )

    def test_account_statement_template_flags_demo_gaps(self):
        template_path = Path(__file__).parents[1] / "report_diff" / "templates.json"
        template = json.loads(template_path.read_text(encoding="utf-8"))["account_statement"]
        before = extract_pdf(
            make_pdf(
                [
                    "NORTHSTAR BANK - ACCOUNT STATEMENT",
                    "Opening Balance: 12,500.00",
                    "Total Credits: 1,000.00",
                    "Total Debits: 50.00",
                    "Closing Balance: 13,450.00",
                    "Member FDIC",
                ]
            ),
            "before.pdf",
            template,
        )
        after = extract_pdf(
            make_pdf(
                [
                    "NORTHSTAR BANK - ACCOUNT STATEMENT",
                    "Opening Balance: 12,500.00",
                    "Total Credits: 1,000.00",
                    "Total Debits: 50.00",
                    "Closing Balance: 13,405.00",
                ]
            ),
            "after.pdf",
            template,
        )

        findings = compare_documents(before, after, template)
        titles = [item["title"] for item in findings]
        self.assertIn("Closing balance equation failed", titles)
        self.assertIn("Required text missing after change: Member FDIC", titles)


if __name__ == "__main__":
    unittest.main()
