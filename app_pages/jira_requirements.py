from __future__ import annotations

import os
from typing import Any

import streamlit as st
from google.genai.errors import APIError
from streamlit.errors import StreamlitSecretNotFoundError

from report_diff.gemini_review import review_findings_against_requirements
from report_diff.jira import JiraIntegrationError, fetch_jira_issue

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")


def _secret(section: str, name: str) -> str:
    try:
        if section:
            values = st.secrets.get(section, {})
            value = values.get(name, "") if hasattr(values, "get") else ""
        else:
            value = st.secrets.get(name, "")
    except StreamlitSecretNotFoundError:
        return ""
    return value if isinstance(value, str) else ""


def _setting(section: str, name: str, environment_name: str) -> str:
    return os.environ.get(environment_name, "").strip() or _secret(section, name).strip()


def _gemini_api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip() or _secret("", "GEMINI_API_KEY")


def _save_jira_assessment(issue: dict[str, Any], result: dict[str, Any]) -> None:
    try:
        assessment = review_findings_against_requirements(
            result["findings"],
            issue["requirements"],
            issue["key"],
            _gemini_api_key(),
            MODEL,
        )
    except ValueError as exc:
        st.error(f"Jira requirement assessment could not be used: {exc}")
        return
    except APIError as exc:
        st.error(
            "Gemini request for Jira assessment failed. Check the API key, model "
            f"availability, network access, and quota. Details: {exc}"
        )
        return
    result["jira_review"] = assessment
    result["jira_review_error"] = None
    result["jira_review_skipped"] = None
    result["jira_issue_key"] = issue["key"]
    st.session_state["comparison_result"] = result
    st.success("Assessment complete. Per-finding results are shown below.")


def _clear_comparison_jira_assessment() -> None:
    result = st.session_state.get("comparison_result")
    if result is None:
        return
    result = dict(result)
    for key in (
        "jira_review",
        "jira_review_error",
        "jira_review_skipped",
        "jira_issue_key",
    ):
        result.pop(key, None)
    st.session_state["comparison_result"] = result


st.set_page_config(page_title="Jira requirements", layout="wide")
st.title("Jira requirements")
st.caption(
    "Load the Jira Cloud issue that defines the intended report change. "
    "Its description and acceptance criteria can then inform the comparison review."
)
st.page_link(
    "app_pages/report_comparison.py",
    label="Back to PDF comparison",
    icon=":material/difference:",
)
st.info(
    "This page reads Jira Cloud only. Configure the site, account email, and API "
    "token through environment variables or Streamlit secrets; credentials are "
    "never entered into or stored in the page."
)

base_url = _setting("jira", "base_url", "JIRA_BASE_URL")
email = _setting("jira", "email", "JIRA_EMAIL")
api_token = _setting("jira", "api_token", "JIRA_API_TOKEN")
configured = bool(base_url and email and api_token)
if not configured:
    st.warning(
        "Jira is not configured. Set JIRA_BASE_URL, JIRA_EMAIL, and JIRA_API_TOKEN "
        "as environment variables or in the [jira] Streamlit secrets section."
    )

loaded_issue = st.session_state.get("jira_issue")
if "jira_issue_input" not in st.session_state:
    st.session_state["jira_issue_input"] = (
        loaded_issue["key"]
        if loaded_issue
        else "https://oshadinikariyawasam.atlassian.net/jira/browse/RDD-1"
    )

with st.form("jira_issue_form"):
    issue_input = st.text_input(
        "Jira issue key or URL",
        key="jira_issue_input",
        persist_state="session",
        help="For example, PROJ-123 or https://example.atlassian.net/browse/PROJ-123.",
    )
    fetch_issue = st.form_submit_button(
        "Load Jira issue",
        type="primary",
        disabled=not configured,
    )

if fetch_issue:
    st.session_state["jira_issue"] = None
    _clear_comparison_jira_assessment()
    if not issue_input.strip():
        st.error("Enter a Jira issue key or URL.")
    else:
        try:
            loaded_issue = fetch_jira_issue(
                base_url, email, api_token, issue_input
            )
        except JiraIntegrationError as exc:
            st.error(str(exc))
        else:
            st.session_state["jira_issue"] = loaded_issue
            st.success(f"Loaded Jira issue {loaded_issue['key']}.")

loaded_issue = st.session_state.get("jira_issue")
if loaded_issue:
    st.subheader("Selected Jira issue")
    st.link_button(
        f"{loaded_issue['key']}: {loaded_issue['summary']}",
        loaded_issue["url"],
        icon=":material/open_in_new:",
    )
    issue_columns = st.columns(2)
    issue_columns[0].metric("Issue type", loaded_issue["issue_type"] or "Not provided")
    issue_columns[1].metric("Status", loaded_issue["status"] or "Not provided")
    if loaded_issue["requirement_fields"]:
        st.caption(
            "Requirement fields found: "
            + ", ".join(loaded_issue["requirement_fields"])
        )
    else:
        st.warning(
            " "
            "The assessment rely on the JIRA issue summary and description."
        )
    if loaded_issue["requirement_fields_truncated"]:
        st.warning(
            "More than 10 Jira fields matched requirement-related names. Only the "
            "first 10 were included; review the issue details before relying on an assessment."
        )
    if loaded_issue["requirements_truncated"]:
        st.warning(
            "Jira requirement text exceeded the local limit and was truncated before "
            "display or AI assessment."
        )
    with st.expander("Requirement details sent for assessment", expanded=True):
        st.text(loaded_issue["requirements"])

    comparison_result = st.session_state.get("comparison_result")
    if comparison_result:
        st.subheader("Current PDF comparison")
        st.caption(
            f"{comparison_result['before_name']} → {comparison_result['after_name']}"
        )
        api_key = _gemini_api_key()
        if not api_key:
            st.warning(
                "Set GEMINI_API_KEY to assess findings against Jira. Existing "
                "deterministic comparison results remain available."
            )
        elif not comparison_result["findings"]:
            st.info("There are no findings to assess against Jira.")
        elif st.button(
            "Assess current comparison against Jira",
            type="primary",
            key="assess_current_comparison_against_jira",
        ):
            _save_jira_assessment(loaded_issue, comparison_result)
        comparison_result = st.session_state.get("comparison_result")
        if (
            comparison_result
            and comparison_result.get("jira_issue_key") == loaded_issue["key"]
            and comparison_result.get("jira_review") is not None
        ):
            jira_review = comparison_result["jira_review"]
            st.subheader("Jira assessment results")
            st.write(jira_review["overall_summary"])

            outcome_labels = {
                "expected_by_requirement": "Valid Gaps based on Jira",
                "requirement_violation": "Invalid Gaps based on Jira",
                "not_specified_or_unclear": "Not specified / unclear Gaps",
            }
            jira_counts = {
                outcome: sum(
                    item["outcome"] == outcome for item in jira_review["triage"]
                )
                for outcome in outcome_labels
            }
            jira_columns = st.columns(len(outcome_labels))
            for column, (outcome, label) in zip(jira_columns, outcome_labels.items()):
                column.metric(label, jira_counts[outcome])

            jira_rows = []
            for item in jira_review["triage"]:
                finding = comparison_result["findings"][item["id"] - 1]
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
                alt="Per-finding assessment results against the selected Jira issue.",
            )
            if len(comparison_result["findings"]) > len(jira_review["triage"]):
                st.caption(
                    f"Jira assessment covers {len(jira_review['triage'])} of "
                    f"{len(comparison_result['findings'])} findings; all findings "
                    "remain in the PDF comparison results."
                )
            st.caption(
                "AI classifications are advisory. Confirm Jira wording and report "
                "evidence with an accountable reviewer."
            )
    else:
        st.info(
            "No PDF comparison is loaded yet. Compare the PDFs on the PDF comparison "
            "page to assess its findings against this Jira issue."
        )

st.caption(
    "Jira descriptions and report snippets are sent to Gemini only when the "
    "configured Gemini API key is available and an assessment is run. Existing "
    "redaction is best-effort; do not use confidential data without approval."
)
