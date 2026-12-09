from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pymupdf as fitz
import streamlit as st
from google.genai.errors import APIError
from streamlit.errors import StreamlitSecretNotFoundError

from report_diff.core import classify_template, compare_documents, extract_pdf
from report_diff.gemini_review import (
    MAX_TRIAGE_FINDINGS,
    review_findings,
    review_findings_against_requirements,
)
from report_diff.visual import PageSide, render_finding_page

ROOT = Path(__file__).parent.parent
TEMPLATES = json.loads((ROOT / "report_diff" / "templates.json").read_text(encoding="utf-8"))
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

st.set_page_config(page_title="Report Diff POC", layout="wide")
st.title("PDF Report Change Analyzer", text_alignment="center")
st.caption(
    "Compare machine-readable report PDFs across system versions. "
    " "
)
st.page_link(
    "app_pages/jira_requirements.py",
    label="Configure Jira requirements",
    icon=":material/assignment:",
)
jira_issue_context = st.session_state.get("jira_issue")
if jira_issue_context:
    st.caption(
        f"Jira context loaded: {jira_issue_context['key']} — "
        f"{jira_issue_context['summary']}"
    )

with st.sidebar:
    st.header("Comparison setup")
    template_id = st.selectbox(
        "Report archetype",
        options=["auto"] + list(TEMPLATES),
        format_func=lambda key: "Auto-detect" if key == "auto" else TEMPLATES[key]["label"],
    )
    st.markdown(
        "**POC limits:** machine-readable PDFs up to 20 MB and 200 pages per file. "
        " "
    )

template: dict[str, Any] = (
    TEMPLATES["generic"] if template_id == "auto" else TEMPLATES[template_id]
)
old_file, new_file = st.columns(2)
with old_file:
    before_upload = st.file_uploader(
        "Before change (baseline PDF)", type=["pdf"], key="before"
    )
with new_file:
    after_upload = st.file_uploader(
        "After change (candidate PDF)", type=["pdf"], key="after"
    )

with st.expander("Try the built-in synthetic statement example"):
    st.write(
        "This generated pair contains a wrong closing balance and a missing footer. "
        "When configured, Gemini receives redacted finding snippets, not the PDF."
    )

    def create_demo_pdf(closing_balance: str, include_footer: bool) -> bytes:
        document = fitz.open()
        page = document.new_page()
        lines = [
            "NORTHSTAR BANK - ACCOUNT STATEMENT",
            "Statement Period: 2026-01-01 to 2026-01-31",
            "Account Number: 123456789012",
            "Opening Balance: 12,500.00",
            "Total Credits: 1,000.00",
            "Total Debits: 50.00",
            f"Closing Balance: {closing_balance}",
            "2026-01-03  Salary Credit  1,000.00",
            "2026-01-04  Monthly Fee  -50.00",
        ]
        for index, line in enumerate(lines):
            page.insert_text((72, 72 + index * 22), line, fontsize=11)
        if include_footer:
            page.insert_text((72, page.rect.height - 30), "Member FDIC", fontsize=9)
        return document.tobytes()

    demo_before = create_demo_pdf("13,450.00", True)
    demo_after = create_demo_pdf("13,405.00", False)
    demo_cols = st.columns(2)
    demo_cols[0].download_button(
        "Download before.pdf", demo_before, "before.pdf", "application/pdf"
    )
    demo_cols[1].download_button(
        "Download after.pdf", demo_after, "after.pdf", "application/pdf"
    )

run_demo = st.button("Compare built-in demo pair")
run_uploads = st.button("Compare uploaded PDFs", type="primary")

if run_demo or run_uploads:
    st.session_state.pop("comparison_result", None)
    st.session_state.pop("category_filter", None)
    st.session_state.pop("visual_finding", None)
    st.session_state["show_deterministic_comparison"] = False
    st.session_state["show_visual_review"] = False
    if run_demo:
        before_bytes, after_bytes = demo_before, demo_after
        before_name, after_name = "before.pdf", "after.pdf"
    elif before_upload is None or after_upload is None:
        st.error("Upload both the before and after PDF files.")
        st.stop()
    else:
        before_bytes, after_bytes = before_upload.getvalue(), after_upload.getvalue()
        before_name, after_name = before_upload.name, after_upload.name

    try:
        before_ir = extract_pdf(before_bytes, before_name, template)
        after_ir = extract_pdf(after_bytes, after_name, template)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    if not before_ir["text"].strip() or not after_ir["text"].strip():
        st.error(
            "At least one PDF has no extractable text. This POC requires machine-readable PDFs; "
            "OCR support is not included."
        )
        st.stop()

    detection = None
    if template_id == "auto":
        detected_id, confidence = classify_template(before_ir["text"], TEMPLATES)
        template = TEMPLATES[detected_id]
        before_ir = extract_pdf(before_bytes, before_name, template)
        after_ir = extract_pdf(after_bytes, after_name, template)
        detection = f"Fingerprint match {confidence:.0%}"

    findings = compare_documents(before_ir, after_ir, template)

    try:
        secret_key = st.secrets.get("GEMINI_API_KEY", "")
    except StreamlitSecretNotFoundError:
        secret_key = ""
    api_key = os.environ.get("GEMINI_API_KEY", secret_key)
    gemini_review = None
    gemini_error = None
    gemini_skipped = None
    jira_review = None
    jira_review_error = None
    jira_review_skipped = None
    if not api_key:
        gemini_skipped = (
            "Gemini API key is missing. Add GEMINI_API_KEY to "
            ".streamlit/secrets.toml or the process environment."
        )
    elif not findings:
        gemini_skipped = "There are no findings to triage."
    else:
        try:
            gemini_review = review_findings(findings, api_key, MODEL)
        except ValueError as exc:
            gemini_error = f"Gemini response could not be used: {exc}"
        except APIError as exc:
            gemini_error = (
                "Gemini request failed. Check the API key, model availability, "
                f"network access, and quota. Details: {exc}"
            )

    jira_issue = st.session_state.get("jira_issue")
    if jira_issue is not None:
        if not api_key:
            jira_review_skipped = (
                "Jira requirements were loaded, but requirement assessment needs "
                "GEMINI_API_KEY. The deterministic findings remain unchanged."
            )
        elif not findings:
            jira_review_skipped = "There are no findings to assess against Jira."
        else:
            try:
                jira_review = review_findings_against_requirements(
                    findings,
                    jira_issue["requirements"],
                    jira_issue["key"],
                    api_key,
                    MODEL,
                )
            except ValueError as exc:
                jira_review_error = f"Jira requirement assessment could not be used: {exc}"
            except APIError as exc:
                jira_review_error = (
                    "Gemini request for Jira assessment failed. Check the API key, "
                    f"model availability, network access, and quota. Details: {exc}"
                )

    st.session_state["comparison_result"] = {
        "findings": findings,
        "before_pdf": before_bytes,
        "after_pdf": after_bytes,
        "before_ir": before_ir,
        "after_ir": after_ir,
        "before_name": before_name,
        "after_name": after_name,
        "template_label": template["label"],
        "detection": detection,
        "gemini_review": gemini_review,
        "gemini_error": gemini_error,
        "gemini_skipped": gemini_skipped,
        "jira_review": jira_review,
        "jira_review_error": jira_review_error,
        "jira_review_skipped": jira_review_skipped,
        "jira_issue_key": jira_issue["key"] if jira_issue else None,
    }

comparison_result = st.session_state.get("comparison_result")
if comparison_result:
    before_ir = comparison_result["before_ir"]
    after_ir = comparison_result["after_ir"]
    findings = comparison_result["findings"]

    st.subheader("AI Review")
    st.caption(
        f" "
        f"After comparison LLM analyzes "
        "their category, severity, page references, and redacted text snippets."
        " "
        " "
    )
    if comparison_result.get("gemini_error"):
        st.error(comparison_result["gemini_error"])
    elif comparison_result.get("gemini_skipped"):
        st.info(comparison_result["gemini_skipped"])

    if comparison_result["gemini_review"] is not None:
        review = comparison_result["gemini_review"]
        st.markdown("#### Triage overview")
        st.write(review["overall_summary"])

        impact_areas = {
            "financial": "Financial",
            "customer": "Customer",
            "regulatory_compliance": "Regulatory / compliance",
            "operational": "Operational",
            "presentation_only": "Presentation only",
            "unclear": "Unclear",
        }
        counts = {
            impact_area: sum(
                item["impact_area"] == impact_area for item in review["triage"]
            )
            for impact_area in impact_areas
        }
        impact_columns = st.columns(len(impact_areas))
        for column, (impact_area, label) in zip(impact_columns, impact_areas.items()):
            column.metric(label, counts[impact_area])

        detailed_triage = []
        for item in review["triage"]:
            finding = findings[item["id"] - 1]
            detailed_triage.append(
                {
                    "Finding ID": item["id"],
                    "Finding": finding["title"],
                    "Category": finding["category"],
                    "Severity": finding["severity"],
                    "Potential impact area": impact_areas[item["impact_area"]],
                    "Before page": finding["before_page"],
                    "After page": finding["after_page"],
                    "Rationale": item["rationale"],
                    "Suggested reviewer check": item["reviewer_action"],
                }
            )
        st.dataframe(
            detailed_triage,
            width="stretch",
            hide_index=True,
            alt="Gemini's advisory impact assessments and suggested reviewer checks.",
        )
        if len(findings) > MAX_TRIAGE_FINDINGS:
            st.caption(
                f"LLM triaged the first {MAX_TRIAGE_FINDINGS} of {len(findings)} "
                "findings; all findings remain available in the deterministic results."
            )
        st.caption(
            "Classifications and suggested checks are advisory"
            " "
        )
        with st.expander("Raw Gemini response"):
            st.json(review)

    jira_review = comparison_result.get("jira_review")
    if comparison_result.get("jira_issue_key"):
        st.subheader("Jira requirement assessment")
        jira_issue = st.session_state.get("jira_issue")
        if jira_issue and jira_issue["key"] == comparison_result["jira_issue_key"]:
            st.link_button(
                f"{jira_issue['key']}: {jira_issue['summary']}",
                jira_issue["url"],
                icon=":material/open_in_new:",
            )
        elif jira_issue:
            st.info(
                f"{jira_issue['key']} is loaded, but this comparison was assessed "
                f"against {comparison_result['jira_issue_key']}. Reassess it on the "
                "Jira requirements page before relying on that result."
            )
        if comparison_result.get("jira_review_error"):
            st.error(comparison_result["jira_review_error"])
        elif comparison_result.get("jira_review_skipped"):
            st.info(comparison_result["jira_review_skipped"])
        if jira_review is not None:
            st.write(jira_review["overall_summary"])
            outcome_labels = {
                "expected_by_requirement": "Invalid Gaps based on Jira",
                "requirement_violation": "Valid Gaps based on Jira",
                "not_specified_or_unclear": "Not specified / unclear Gaps",
            }
            jira_counts = {
                outcome: sum(item["outcome"] == outcome for item in jira_review["triage"])
                for outcome in outcome_labels
            }
            jira_columns = st.columns(len(outcome_labels))
            for column, (outcome, label) in zip(jira_columns, outcome_labels.items()):
                column.metric(label, jira_counts[outcome])

            jira_rows = []
            for item in jira_review["triage"]:
                finding = findings[item["id"] - 1]
                jira_rows.append(
                    {
                        "Finding ID": item["id"],
                        "Finding": finding["title"],
                        "Category": finding["category"],
                        "Severity": finding["severity"],
                        "Jira assessment": outcome_labels[item["outcome"]],
                        "Requirement evidence": item["requirement_evidence"],
                        "Rationale": item["rationale"],
                        "Reviewer check": item["reviewer_action"],
                    }
                )
            st.dataframe(
                jira_rows,
                width="stretch",
                hide_index=True,
                alt="AI assessment of report findings against the selected Jira issue requirements.",
            )
            if len(findings) > MAX_TRIAGE_FINDINGS:
                st.caption(
                    f"Jira assessment covers the first {MAX_TRIAGE_FINDINGS} of "
                    f"{len(findings)} findings; all findings remain in the deterministic results."
                )
            st.caption(
                "AI classifications are advisory. Jira wording and report evidence "
                "must be confirmed by an accountable reviewer."
            )

    if not st.session_state.get("show_deterministic_comparison", False):
        if st.button("Show deterministic comparison"):
            st.session_state["show_deterministic_comparison"] = True
    if st.session_state.get("show_deterministic_comparison", False):
        st.subheader("Deterministic comparison")
        st.caption(
            f"Showing latest comparison: {comparison_result['before_name']} → "
            f"{comparison_result['after_name']} · {comparison_result['template_label']}"
        )
        if comparison_result["detection"]:
            st.info(
                f"Detected archetype: {comparison_result['template_label']} "
                #f"({comparison_result['detection']})."
            )
        metric_columns = st.columns(4)
        metric_columns[0].metric("Findings", len(findings))
        metric_columns[1].metric(
            "High severity", sum(item["severity"] == "High" for item in findings)
        )
        metric_columns[2].metric(
            "Content / numeric",
            sum(item["category"] in {"Content", "Numeric/Formula"} for item in findings),
        )
        metric_columns[3].metric(
            "Layout / footer",
            sum(item["category"] in {"Layout/Geometry", "Header/Footer"} for item in findings),
        )

        categories = sorted({item["category"] for item in findings})
        selected_categories = st.multiselect(
            "Filter gap categories",
            options=categories,
            default=categories,
            key="category_filter",
        )
        st.caption(
            "Changing this filter keeps the current comparison. Click a compare button "
            "after changing PDFs or the report archetype."
        )
        visible_finding_indices = [
            index
            for index, item in enumerate(findings)
            if item["category"] in selected_categories
        ]
        visible_findings = [findings[index] for index in visible_finding_indices]
        if visible_findings:
            visible_findings = [
                {"Finding ID": index + 1, **finding}
                for index, finding in zip(visible_finding_indices, visible_findings)
            ]
            st.dataframe(
                visible_findings,
                width="stretch",
                hide_index=True,
                alt="Deterministic differences detected between the before and after reports.",
                column_config={
                    "before_page": st.column_config.NumberColumn(
                        "Before PDF page", help="Page number in the baseline/before PDF."
                    ),
                    "after_page": st.column_config.NumberColumn(
                        "After PDF page", help="Page number in the candidate/after PDF."
                    ),
                },
            )
            st.download_button(
                "Download findings as JSON",
                json.dumps(visible_findings, indent=2, ensure_ascii=False),
                "report-diff-findings.json",
                "application/json",
            )
            st.toggle(
                "Inspect gaps on the PDF pages",
                key="show_visual_review",
            )
            if st.session_state["show_visual_review"]:
                finding_options = [
                    (
                        f"{finding_index + 1}. {finding['title']} "
                        f"(before: {finding['before_page'] or '—'}, "
                        f"after: {finding['after_page'] or '—'})"
                    )
                    for finding_index, finding in zip(
                        visible_finding_indices, visible_findings
                    )
                ]
                if st.session_state.get("visual_finding") not in finding_options:
                    st.session_state.pop("visual_finding", None)
                selected_option = st.selectbox(
                    "Select a finding to inspect",
                    options=finding_options,
                    key="visual_finding",
                )
                selected_index = finding_options.index(selected_option)
                selected_finding = findings[visible_finding_indices[selected_index]]
                page_columns = st.columns(2)
                page_views: tuple[tuple[PageSide, Any, str], ...] = (
                    ("before", page_columns[0], "Before PDF"),
                    ("after", page_columns[1], "After PDF"),
                )
                for side, column, label in page_views:
                    page_number = selected_finding[f"{side}_page"]
                    with column:
                        st.markdown(
                            f"#### {label}"
                            + (
                                f" · page {page_number}"
                                if page_number is not None
                                else ""
                            )
                        )
                        if page_number is None:
                            st.info("This finding has no page reference for this PDF.")
                            continue
                        image, highlight_kind, region_count = render_finding_page(
                            comparison_result[f"{side}_pdf"],
                            comparison_result[f"{side}_ir"],
                            selected_finding,
                            side,
                            comparison_result[
                                "after_ir" if side == "before" else "before_ir"
                            ],
                        )
                        alt_detail = (
                            "with a highlighted text region"
                            if highlight_kind == "text"
                            else "with the text area outlined"
                            if highlight_kind == "content"
                            else "with the page boundary highlighted"
                            if highlight_kind == "page"
                            else "without a precise text highlight"
                        )
                        st.image(
                            image,
                            width="stretch",
                            alt=f"{label}, page {page_number}, {alt_detail}.",
                        )
                        if highlight_kind == "text":
                            st.caption(
                                f"{region_count} matching text region(s) highlighted."
                            )
                        elif highlight_kind == "content":
                            st.caption(
                                "Outlined the page's text area for this margin finding."
                            )
                        elif highlight_kind == "page":
                            st.caption(
                                "Highlighted the page boundary for this structural finding."
                            )
                        else:
                            st.info(
                                "The page is shown, but no exact text region could be "
                                "matched for this finding."
                            )
        elif not findings:
            st.success("No differences detected by the configured checks.")
        else:
            st.info("No findings match the selected categories.")

    with st.expander("Extraction summary"):
        st.write(
            {
                "before_pages": before_ir["page_count"],
                "after_pages": after_ir["page_count"],
                "before_key_fields": before_ir["key_values"],
                "after_key_fields": after_ir["key_values"],
                "before_table_like_rows": len(before_ir["table_rows"]),
                "after_table_like_rows": len(after_ir["table_rows"]),
            }
        )

st.divider()
st.caption(
    "This is a proof of concept, not a production banking control. "
    "Validate report-specific rules and false-positive rates before operational use."
)
