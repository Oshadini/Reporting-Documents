# PDF Report Change Analyzer (POC)

A Streamlit proof of concept for comparing machine-readable PDF reports before
and after a system change. It keeps extraction and deterministic comparison
local. Gemini is optional and automatically triages detected differences when
an API key is configured; the PDFs are never uploaded to Gemini.

## What this POC does

- Extracts page dimensions, text lines, line bounding boxes/font sizes, simple
  key-value fields, and table-like rows into a shared document representation.
- Compares normalized key fields and report text, checks configured required
  terms, detects page-count/page-size and text-margin/position changes, overlapping
  blocks, and text outside page bounds.
- Offers a visual review of referenced before/after PDF pages, highlighting
  matching text or the relevant content area/page boundary when available.
- Carries page provenance into separate `before_page` and `after_page` fields for
  content, table, required-text, formula, and layout findings. Findings about
  added/removed pages point to the first changed page in the relevant document;
  added or removed content has a page number only on the side where it exists.
- Runs template-configured arithmetic checks (the sample account statement
  checks opening balance + credits - debits = closing balance).
- Provides a configured fingerprint-based archetype suggestion with manual
  override; keeps comparison results while filtering by gap category and severity,
  and exports JSON.
- Optionally asks Gemini to assess the potential impact area for up to 20 findings:
  financial, customer, regulatory/compliance, operational, presentation-only, or
  unclear. The triage view includes an overall summary, impact-area counts, an
  evidence-based rationale, and a suggested reviewer check for each finding.
  Treat its output as advisory, not a control decision.
- Adds a separate Jira Cloud page for loading an issue by key or URL. It reads
  the description plus relevant acceptance-criteria/requirement custom fields and
  optionally asks Gemini to assess each PDF finding against Jira. The results
  display only findings classified as expected by a Jira requirement; other
  classifications are not shown there. Deterministic findings are preserved,
  and Jira-based classification is advisory.

This demonstrates the scalable pattern: shared extraction/diff code plus
configuration for report archetypes, rather than a parser per report type. The
included starter archetypes are account/GL statements, customer letters/notices,
tabular schedules/advices, and generic reports. Auto-detection is a starter
fingerprint match, not a trained classifier. New report types still need
business-owned template settings and validation against representative PDFs.

## Setup on Windows

From this directory in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .streamlit\secrets.toml.example .streamlit\secrets.toml
```

Paste your Google AI Studio key into `.streamlit\secrets.toml`:

```toml
GEMINI_API_KEY = "your-key"
```

That file is git-ignored. Alternatively set `GEMINI_API_KEY` in the process
environment. To choose another primary model, set `GEMINI_MODEL`; the default is
`gemini-3.5-flash-lite`. If that model responds with HTTP 503, the app retries
once with `gemini-3.1-flash-lite`, a model Google lists with free-tier input and
output. Set `GEMINI_FALLBACK_MODEL` to choose a different fallback. Model
availability and free-tier quotas still depend on your project and can change;
the fallback cannot bypass exhausted account-wide quotas. Free-tier usage may
use submitted content to improve Google products. Do not send confidential
bank/customer data under free-tier terms without explicit
organizational/legal approval. Reconfirm model access, quotas, and terms in
Google AI Studio before use.

## Jira Cloud requirements

Configure Jira Cloud credentials through environment variables (recommended)
or the `[jira]` section of Streamlit secrets. For example, in PowerShell:

```powershell
$env:JIRA_BASE_URL = "https://your-site.atlassian.net"
$env:JIRA_EMAIL = "reviewer@example.com"
$env:JIRA_API_TOKEN = "your-jira-api-token"
```

Equivalent Streamlit secrets:

```toml
[jira]
base_url = "https://your-site.atlassian.net"
email = "reviewer@example.com"
api_token = "your-jira-api-token"
```

Open **Jira requirements**, load the issue key or URL, then compare PDFs on the
PDF comparison page. If a comparison already exists, the Jira page also offers
an explicit action to assess it against the loaded issue. Jira text is bounded
and redacted before being sent to Gemini; redaction is best-effort. The configured
Gemini provider receives selected Jira requirement text and finding snippets
whenever an assessment runs. Confirm this processing is approved for your
organization before using confidential Jira or report data.

Start the app:

```powershell
streamlit run app.py
```

Run the local tests:

```powershell
python -m unittest discover -s tests
```

## Demo inputs

The built-in demo pair reads `demo_pdfs/Before.pdf` and `demo_pdfs/After.pdf`.
Place the PDFs in that folder, then click **Compare built-in demo pair**. The
**Try the built-in PDF pair** expander also provides download buttons for those
files. These local PDF files are ignored by Git; provide them separately in any
environment where you want to run the built-in comparison.

## Gemini and sensitive banking data

When a Gemini API key is configured, triage runs automatically after a
comparison. Google's current free-tier terms state that submitted content may
be used to improve its products. Confirm that the documents and extracted
changes are approved for that processing by Google under your organization's
data-protection, vendor, retention, and regulatory requirements. The app sends
only up to 20 finding snippets, not complete reports, and masks email
addresses, phone-like strings, and long digit identifiers. Redaction is
best-effort: snippets may still contain sensitive information. Use
synthetic/de-identified inputs for the POC; never treat regex masking as an
approval or a complete PII control.

When Gemini is not configured, all local deterministic checks continue to work.

## Scope and next steps before production

This POC accepts text-based PDFs only. It does not OCR scans, infer business
intent, reconcile against a source system, or guarantee that arbitrary PDF
tables are parsed correctly. Table-like row detection is heuristic. The
included statement arithmetic rule is a template example, not a universal
accounting rule.

For production, add approved OCR/layout extraction where needed, robust table
recognition, template versioning/ownership, source-system reconciliation,
field-level expected tolerances, reviewer disposition/audit trails, access
controls, encrypted storage, retention policy, model governance, and measured
precision/recall on representative reports. Validate all required disclosures
and equations with business/control owners.
