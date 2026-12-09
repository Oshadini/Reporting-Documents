import streamlit as st

st.session_state.setdefault("jira_issue", None)

page = st.navigation(
    [
        st.Page(
            "app_pages/report_comparison.py",
            title="PDF comparison",
            icon=":material/difference:",
            help=(
                "Compare before-and-after PDF reports, review deterministic "
                "findings, and see optional AI assessments."
            ),
        ),
        st.Page(
            "app_pages/jira_requirements.py",
            title="Jira requirements",
            icon=":material/assignment:",
            help=(
                "Load a Jira Cloud issue's requirements and assess the current "
                "PDF comparison against its acceptance criteria."
            ),
        ),
    ],
    position="top",
)
page.run()
