import unittest

import pymupdf as fitz

from report_diff.core import extract_pdf
from report_diff.visual import _highlight_regions, render_finding_page


TEMPLATE = {
    "required_terms": [],
    "required_footer_terms": [],
    "critical_labels": [],
    "key_aliases": {},
}


def make_pdf(lines):
    document = fitz.open()
    page = document.new_page()
    for index, line in enumerate(lines):
        page.insert_text((72, 72 + index * 20), line)
    return document.tobytes()


class PdfVisualizationTests(unittest.TestCase):
    def test_highlights_the_matching_key_field_line(self):
        pdf_bytes = make_pdf(
            ["Opening Balance: 125.00", "Closing Balance: 125.00"]
        )
        document_ir = extract_pdf(pdf_bytes, "statement.pdf", TEMPLATE)
        finding = {
            "title": "Key field changed: closing_balance",
            "category": "Numeric/Formula",
            "before": "125.00",
            "after": "124.00",
            "before_page": 1,
            "after_page": 1,
        }

        image, highlight_kind, region_count = render_finding_page(
            pdf_bytes, document_ir, finding, "before", document_ir
        )

        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(highlight_kind, "text")
        self.assertEqual(region_count, 1)

    def test_short_key_field_label_does_not_highlight_unrelated_substring(self):
        pdf_bytes = make_pdf(
            ["Non-Maintenance NRV Fee  0.00", "REF NO: -209300190136-PRADEEP"]
        )
        document_ir = extract_pdf(pdf_bytes, "statement.pdf", TEMPLATE)
        finding = {
            "title": "Key field changed: no",
            "category": "Numeric/Formula",
            "before": "-209223188031-PRADEEP",
            "after": "-209300190136-PRADEEP",
            "before_page": 1,
            "after_page": 1,
        }

        regions, highlight_kind = _highlight_regions(
            document_ir["pages"][0]["lines"], finding, "after", []
        )

        self.assertEqual(highlight_kind, "text")
        self.assertEqual(len(regions), 1)
        self.assertEqual(
            tuple(regions[0]),
            document_ir["pages"][0]["lines"][1]["bbox"],
        )

    def test_does_not_highlight_report_text_present_on_both_pages(self):
        before_bytes = make_pdf(["Standard Charge (INR)"])
        after_document = fitz.open()
        after_document.new_page().insert_text((72, 72), "A different first page")
        after_page = after_document.new_page()
        after_page.insert_text((72, 72), "Standard Charge")
        after_page.insert_text((72, 92), "(INR)")
        after_bytes = after_document.tobytes()
        after_document.close()
        before_ir = extract_pdf(before_bytes, "before.pdf", TEMPLATE)
        after_ir = extract_pdf(after_bytes, "after.pdf", TEMPLATE)
        finding = {
            "title": "Report text changed",
            "category": "Content",
            "before": "Standard Charge (INR)",
            "after": "",
            "before_page": 1,
            "after_page": None,
        }

        _, highlight_kind, region_count = render_finding_page(
            before_bytes, before_ir, finding, "before", after_ir
        )

        self.assertEqual(highlight_kind, "none")
        self.assertEqual(region_count, 0)

    def test_highlights_page_boundary_for_structural_findings(self):
        pdf_bytes = make_pdf(["A report"])
        document_ir = extract_pdf(pdf_bytes, "report.pdf", TEMPLATE)
        finding = {
            "title": "Page count changed",
            "category": "Layout/Geometry",
            "before": "1",
            "after": "2",
            "before_page": 1,
            "after_page": None,
        }

        image, highlight_kind, region_count = render_finding_page(
            pdf_bytes, document_ir, finding, "before", document_ir
        )

        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(highlight_kind, "page")
        self.assertEqual(region_count, 1)

    def test_highlights_both_lines_for_overlap_findings(self):
        pdf_bytes = make_pdf(["First overlapping block", "Second overlapping block"])
        document_ir = extract_pdf(pdf_bytes, "report.pdf", TEMPLATE)
        finding = {
            "title": "Text blocks overlap",
            "category": "Layout/Geometry",
            "before": "",
            "after": "First overlapping block / Second overlapping block",
            "before_page": None,
            "after_page": 1,
        }

        image, highlight_kind, region_count = render_finding_page(
            pdf_bytes, document_ir, finding, "after", document_ir
        )

        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(highlight_kind, "text")
        self.assertEqual(region_count, 2)


if __name__ == "__main__":
    unittest.main()
