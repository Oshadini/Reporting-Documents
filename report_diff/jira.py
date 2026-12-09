"""Read Jira Cloud issue requirements for report finding assessment."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import requests

MAX_REQUIREMENT_CHARS = 12_000
_ISSUE_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,39}-[1-9]\d*$")
_REQUIREMENT_FIELD_TERMS = (
    "acceptance criteria",
    "requirement",
    "definition of done",
    "business rule",
    "scope",
)


class JiraIntegrationError(ValueError):
    """A safe, user-facing Jira configuration or API error."""


def _validate_base_url(base_url: str) -> str:
    parsed = urlsplit(base_url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".atlassian.net")
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise JiraIntegrationError(
            "JIRA_BASE_URL must be an HTTPS Jira Cloud site URL, "
            "for example https://example.atlassian.net."
        )
    return f"https://{parsed.netloc.lower()}"


def _issue_key(issue_input: str, base_url: str) -> str:
    value = issue_input.strip()
    if "://" not in value:
        if not _ISSUE_KEY.fullmatch(value):
            raise JiraIntegrationError(
                "Enter a Jira issue key such as PROJ-123 or a Jira Cloud issue URL."
            )
        return value

    issue_url = urlsplit(value)
    configured_url = urlsplit(base_url)
    if (
        issue_url.scheme != "https"
        or issue_url.netloc.lower() != configured_url.netloc.lower()
        or issue_url.username
        or issue_url.password
        or issue_url.query
        or issue_url.fragment
    ):
        raise JiraIntegrationError(
            "The issue URL must use the configured Jira Cloud site and must not "
            "contain query parameters."
        )
    match = re.search(
        r"/(?:browse|issues)/([A-Z][A-Z0-9_]{1,39}-[1-9]\d*)/?$",
        issue_url.path,
    )
    if not match:
        raise JiraIntegrationError(
            "The Jira URL must point to an issue, such as /browse/PROJ-123."
        )
    return match.group(1)


def _check_response(response: requests.Response, operation: str) -> Any:
    if response.status_code == 401:
        raise JiraIntegrationError(
            "Jira authentication failed. Check the configured account email and API token."
        )
    if response.status_code == 403:
        raise JiraIntegrationError(
            "Jira denied access. Confirm the account can view this issue and its fields."
        )
    if response.status_code == 404:
        raise JiraIntegrationError(
            "Jira could not find the issue or field metadata. Check the issue key and access."
        )
    if response.status_code >= 400:
        raise JiraIntegrationError(
            f"Jira {operation} failed with HTTP {response.status_code}."
        )
    try:
        return response.json()
    except ValueError as exc:
        raise JiraIntegrationError(
            f"Jira returned an unreadable response while {operation}."
        ) from exc


def _request_json(
    url: str,
    email: str,
    api_token: str,
    operation: str,
    *,
    params: dict[str, str] | None = None,
) -> Any:
    try:
        response = requests.get(
            url,
            params=params,
            auth=(email, api_token),
            headers={"Accept": "application/json"},
            timeout=(5, 20),
        )
    except requests.Timeout as exc:
        raise JiraIntegrationError(f"Jira timed out while {operation}.") from exc
    except requests.ConnectionError as exc:
        raise JiraIntegrationError(
            f"Could not connect to Jira while {operation}. Check the site URL and network."
        ) from exc
    return _check_response(response, operation)


def _adf_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_adf_text(item) for item in value)
    if not isinstance(value, dict):
        return ""

    node_type = value.get("type")
    text = value.get("text", "")
    content = _adf_text(value.get("content", []))
    if node_type in {"paragraph", "heading", "listItem", "tableRow"}:
        return f"{text}{content}\n"
    if node_type == "tableCell":
        return f"{text}{content} | "
    return f"{text}{content}"


def _field_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(filter(None, (_field_text(item) for item in value)))
    if isinstance(value, dict):
        if "content" in value:
            return _adf_text(value).strip()
        for key in ("value", "name"):
            if isinstance(value.get(key), str):
                return value[key].strip()
    return ""


def fetch_jira_issue(
    base_url: str, email: str, api_token: str, issue_input: str
) -> dict[str, Any]:
    """Fetch one Jira Cloud issue and only its relevant requirement fields."""
    normalized_base_url = _validate_base_url(base_url)
    if not email.strip() or not api_token.strip():
        raise JiraIntegrationError(
            "Configure JIRA_EMAIL and JIRA_API_TOKEN before connecting to Jira."
        )
    key = _issue_key(issue_input, normalized_base_url)

    field_data = _request_json(
        f"{normalized_base_url}/rest/api/3/field",
        email,
        api_token,
        "loading issue field definitions",
    )
    if not isinstance(field_data, list):
        raise JiraIntegrationError("Jira returned unexpected field metadata.")
    requirement_fields = [
        field
        for field in field_data
        if isinstance(field, dict)
        and isinstance(field.get("id"), str)
        and isinstance(field.get("name"), str)
        and any(
            term in field["name"].casefold()
            for term in _REQUIREMENT_FIELD_TERMS
        )
    ]
    fields_truncated = len(requirement_fields) > 10
    requirement_fields = requirement_fields[:10]

    requested_fields = [
        "summary",
        "description",
        "issuetype",
        "status",
        "labels",
        "components",
        "project",
        *(field["id"] for field in requirement_fields),
    ]
    issue_data = _request_json(
        f"{normalized_base_url}/rest/api/3/issue/{key}",
        email,
        api_token,
        "loading the issue",
        params={"fields": ",".join(requested_fields)},
    )
    if not isinstance(issue_data, dict) or not isinstance(issue_data.get("fields"), dict):
        raise JiraIntegrationError("Jira returned an unexpected issue response.")

    fields = issue_data["fields"]
    summary = _field_text(fields.get("summary")) or key
    sections = [f"Issue summary:\n{summary}"]
    description = _field_text(fields.get("description"))
    if description:
        sections.append(f"Issue description:\n{description}")
    included_field_names: list[str] = []
    for field in requirement_fields:
        field_value = _field_text(fields.get(field["id"]))
        if field_value:
            sections.append(f"{field['name']}:\n{field_value}")
            included_field_names.append(field["name"])
    requirement_text = "\n\n".join(sections)
    truncated = len(requirement_text) > MAX_REQUIREMENT_CHARS

    return {
        "key": key,
        "url": f"{normalized_base_url}/browse/{key}",
        "summary": summary,
        "issue_type": _field_text(fields.get("issuetype")),
        "status": _field_text(fields.get("status")),
        "requirement_fields": included_field_names,
        "requirement_fields_truncated": fields_truncated,
        "requirements": requirement_text[:MAX_REQUIREMENT_CHARS],
        "requirements_truncated": truncated,
    }
