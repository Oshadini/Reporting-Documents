"""Local PDF extraction and deterministic report comparison."""

from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from typing import Any

import pymupdf as fitz

MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 200
_KEY_VALUE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9 /().&_-]{1,60}?)\s*:\s*(.*?)\s*$"
)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class PdfBlock:
    page: int
    text: str
    bbox: tuple[float, float, float, float]
    font_size: float
    font_names: tuple[str, ...]
    zone: str


def _canonical_label(label: str, aliases: dict[str, str]) -> str:
    normalized = re.sub(r"\s+", " ", label.strip().lower())
    return aliases.get(normalized, re.sub(r"[^a-z0-9]+", "_", normalized).strip("_"))


def _extract_key_value(line: str, aliases: dict[str, str]) -> tuple[str, str] | None:
    match = _KEY_VALUE.match(line)
    if not match or not match.group(2).strip():
        return None
    key = _canonical_label(match.group(1), aliases)
    if key == "no":
        return None
    return key, match.group(2).strip()


def extract_pdf(pdf_bytes: bytes, filename: str, template: dict[str, Any]) -> dict[str, Any]:
    """Extract machine-readable text and a common structural representation."""
    if not pdf_bytes:
        raise ValueError(f"{filename}: the uploaded file is empty.")
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise ValueError(f"{filename}: exceeds the 20 MB POC limit.")

    try:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except (fitz.FileDataError, fitz.EmptyFileError) as exc:
        raise ValueError(f"{filename}: this is not a readable PDF.") from exc

    with document:
        if document.needs_pass:
            raise ValueError(f"{filename}: password-protected PDFs are not supported.")
        if document.page_count > MAX_PDF_PAGES:
            raise ValueError(f"{filename}: exceeds the {MAX_PDF_PAGES}-page POC limit.")
        if document.page_count == 0:
            raise ValueError(f"{filename}: the PDF contains no pages.")

        pages: list[dict[str, Any]] = []
        all_lines: list[str] = []
        line_pages: list[int] = []
        all_blocks: list[PdfBlock] = []
        key_values: dict[str, str] = {}
        key_value_pages: dict[str, int] = {}
        key_value_lines: set[str] = set()
        aliases = template.get("key_aliases", {})

        for page_number, page in enumerate(document, start=1):
            page_dict = page.get_text("dict", sort=True)
            page_lines: list[dict[str, Any]] = []

            for block in page_dict["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    text = "".join(span.get("text", "") for span in spans).strip()
                    if not text:
                        continue
                    bbox = tuple(float(value) for value in line["bbox"])
                    font_size = max(
                        (float(span.get("size", 0.0)) for span in spans),
                        default=0.0,
                    )
                    font_names = tuple(
                        sorted(
                            {
                                str(span.get("font", ""))
                                for span in spans
                                if span.get("font")
                            }
                        )
                    )
                    zone = (
                        "header"
                        if bbox[3] <= page.rect.height * 0.12
                        else "footer"
                        if bbox[1] >= page.rect.height * 0.88
                        else "body"
                    )
                    page_lines.append(
                        {
                            "text": text,
                            "bbox": bbox,
                            "font_size": font_size,
                            "font_names": font_names,
                            "zone": zone,
                        }
                    )
                    all_lines.append(text)
                    line_pages.append(page_number)
                    all_blocks.append(
                        PdfBlock(page_number, text, bbox, font_size, font_names, zone)
                    )
                    pair = _extract_key_value(text, aliases)
                    if pair:
                        key, value = pair
                        key_values.setdefault(key, value)
                        key_value_pages.setdefault(key, page_number)
                        key_value_lines.add(text)

            page_lines.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
            pages.append(
                {
                    "number": page_number,
                    "width": float(page.rect.width),
                    "height": float(page.rect.height),
                    "lines": page_lines,
                }
            )

    row_pattern = template.get("row_key_pattern")
    table_rows: list[str] = []
    table_row_pages: list[int] = []
    for line, page_number in zip(all_lines, line_pages):
        if (row_pattern and re.search(row_pattern, line)) or len(
            re.findall(r"\s{2,}", line)
        ) >= 2:
            table_rows.append(line)
            table_row_pages.append(page_number)
    return {
        "filename": filename,
        "page_count": len(pages),
        "pages": pages,
        "lines": all_lines,
        "line_pages": line_pages,
        "blocks": all_blocks,
        "key_values": key_values,
        "key_value_pages": key_value_pages,
        "key_value_lines": key_value_lines,
        "table_rows": table_rows,
        "table_row_pages": table_row_pages,
        "text": "\n".join(all_lines),
    }


def _number_from_value(value: str) -> float | None:
    cleaned = value.strip()
    is_parenthesized_negative = cleaned.startswith("(") and cleaned.endswith(")")
    match = _NUMBER.search(cleaned.replace(",", ""))
    if not match:
        return None
    number = float(match.group())
    return -abs(number) if is_parenthesized_negative else number


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _keyed_table_rows(
    document: dict[str, Any], row_pattern: str | None
) -> dict[str, tuple[str, int]]:
    rows: dict[str, tuple[str, int]] = {}
    occurrences: dict[str, int] = defaultdict(int)
    for row, page in zip(document["table_rows"], document["table_row_pages"]):
        match = re.search(row_pattern, row) if row_pattern else None
        key = match.group(1) if match and match.lastindex else row.strip().split()[0]
        occurrences[key] += 1
        rows[f"{key}#{occurrences[key]}"] = (row, page)
    return rows


def _page_for_text(document: dict[str, Any], text: str) -> int | None:
    normalized_text = _normalise_text(text)
    if not normalized_text:
        return None
    for page in document["pages"]:
        page_text = _normalise_text("\n".join(line["text"] for line in page["lines"]))
        if normalized_text in page_text:
            return page["number"]
    return None


def _finding(
    category: str,
    severity: str,
    title: str,
    before: str = "",
    after: str = "",
    page: int | None = None,
    *,
    before_page: int | None = None,
    after_page: int | None = None,
) -> dict[str, Any]:
    if page is not None:
        before_page = page if before_page is None else before_page
        after_page = page if after_page is None else after_page
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "before": before,
        "after": after,
        "before_page": before_page,
        "after_page": after_page,
    }


def _check_balance_rules(
    before_doc: dict[str, Any],
    after_doc: dict[str, Any],
    template: dict[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rule in template.get("validation_rules", []):
        labels = rule["inputs"]
        operators = rule.get("operators", [1] * len(labels))
        tolerance = float(rule.get("tolerance", 0.01))
        output_label = rule["output"]

        def evaluate(document: dict[str, Any]) -> tuple[float, float] | None:
            values = document["key_values"]
            if any(label not in values for label in labels + [output_label]):
                return None
            inputs = [_number_from_value(values[label]) for label in labels]
            output = _number_from_value(values[output_label])
            if output is None or any(value is None for value in inputs):
                return None
            expected = sum(
                float(value) * float(operator)
                for value, operator in zip(inputs, operators)
            )
            return expected, output

        before_result = evaluate(before_doc)
        after_result = evaluate(after_doc)
        before_failed = (
            before_result is not None
            and abs(before_result[0] - before_result[1]) > tolerance
        )
        after_failed = (
            after_result is not None
            and abs(after_result[0] - after_result[1]) > tolerance
        )
        if after_failed:
            expected, actual = after_result
            findings.append(
                _finding(
                    "Numeric/Formula",
                    "High",
                    f"{rule.get('name', 'Configured arithmetic check')} failed",
                    (
                        f"Before passed (expected {before_result[0]:,.2f}, "
                        f"reported {before_result[1]:,.2f})"
                        if before_result and not before_failed
                        else "Before did not pass this check"
                    ),
                    f"Expected {expected:,.2f}; reported {actual:,.2f}",
                    before_page=before_doc["key_value_pages"].get(output_label),
                    after_page=after_doc["key_value_pages"].get(output_label),
                )
            )
    return findings


def _layout_findings(
    before_doc: dict[str, Any],
    after_doc: dict[str, Any],
    tolerance: float,
    footer_terms: list[str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if before_doc["page_count"] != after_doc["page_count"]:
        findings.append(
            _finding(
                "Layout/Geometry",
                "Medium",
                "Page count changed",
                str(before_doc["page_count"]),
                str(after_doc["page_count"]),
                before_page=(
                    min(before_doc["page_count"], after_doc["page_count"]) + 1
                    if before_doc["page_count"] > after_doc["page_count"]
                    else None
                ),
                after_page=(
                    min(before_doc["page_count"], after_doc["page_count"]) + 1
                    if after_doc["page_count"] > before_doc["page_count"]
                    else None
                ),
            )
        )

    for page_number, page in enumerate(after_doc["pages"], start=1):
        width, height = page["width"], page["height"]
        for line in page["lines"]:
            x0, y0, x1, y1 = line["bbox"]
            if x0 < -1 or y0 < -1 or x1 > width + 1 or y1 > height + 1:
                findings.append(
                    _finding(
                        "Layout/Geometry",
                        "High",
                        "Text block extends beyond the page boundary",
                        "",
                        line["text"][:180],
                        after_page=page_number,
                    )
                )
                break
        lines = page["lines"]
        for line_index, first in enumerate(lines):
            x0, y0, x1, y1 = first["bbox"]
            first_area = max(0.0, x1 - x0) * max(0.0, y1 - y0)
            if first_area == 0:
                continue
            for second in lines[line_index + 1 :]:
                a0, b0, a1, b1 = second["bbox"]
                if b0 >= y1:
                    break
                overlap_width = max(0.0, min(x1, a1) - max(x0, a0))
                overlap_height = max(0.0, min(y1, b1) - max(y0, b0))
                second_area = max(0.0, a1 - a0) * max(0.0, b1 - b0)
                overlap_area = overlap_width * overlap_height
                if (
                    first["text"] != second["text"]
                    and min(first_area, second_area) > 0
                    and overlap_area / min(first_area, second_area) >= 0.4
                ):
                    findings.append(
                        _finding(
                            "Layout/Geometry",
                            "High",
                            "Text blocks overlap",
                            "",
                            f"{first['text'][:100]} / {second['text'][:100]}",
                            after_page=page_number,
                        )
                    )
                    break
            else:
                continue
            break

    shared_pages = min(before_doc["page_count"], after_doc["page_count"])
    for index in range(shared_pages):
        old_page = before_doc["pages"][index]
        new_page = after_doc["pages"][index]
        if (
            abs(old_page["width"] - new_page["width"]) > tolerance
            or abs(old_page["height"] - new_page["height"]) > tolerance
        ):
            findings.append(
                _finding(
                    "Layout/Geometry",
                    "Medium",
                    f"Page {index + 1} dimensions changed",
                    f"{old_page['width']:.1f} x {old_page['height']:.1f} pt",
                    f"{new_page['width']:.1f} x {new_page['height']:.1f} pt",
                    before_page=index + 1,
                    after_page=index + 1,
                )
            )
        if old_page["lines"] and new_page["lines"]:
            old_boxes = [line["bbox"] for line in old_page["lines"]]
            new_boxes = [line["bbox"] for line in new_page["lines"]]
            old_content = (
                min(box[0] for box in old_boxes),
                min(box[1] for box in old_boxes),
                max(box[2] for box in old_boxes),
                max(box[3] for box in old_boxes),
            )
            new_content = (
                min(box[0] for box in new_boxes),
                min(box[1] for box in new_boxes),
                max(box[2] for box in new_boxes),
                max(box[3] for box in new_boxes),
            )
            old_margins = (
                old_content[0],
                old_content[1],
                old_page["width"] - old_content[2],
                old_page["height"] - old_content[3],
            )
            new_margins = (
                new_content[0],
                new_content[1],
                new_page["width"] - new_content[2],
                new_page["height"] - new_content[3],
            )
            if any(
                abs(old_margin - new_margin) > tolerance
                for old_margin, new_margin in zip(old_margins, new_margins)
            ):
                findings.append(
                    _finding(
                        "Layout/Geometry",
                        "Medium",
                        f"Text content margins shifted on page {index + 1}",
                        "left/top/right/bottom: "
                        + ", ".join(f"{value:.1f} pt" for value in old_margins),
                        "left/top/right/bottom: "
                        + ", ".join(f"{value:.1f} pt" for value in new_margins),
                        before_page=index + 1,
                        after_page=index + 1,
                    )
                )

    old_by_text: dict[tuple[int, str], deque[PdfBlock]] = defaultdict(deque)
    for block in before_doc["blocks"]:
        old_by_text[(block.page, _normalise_text(block.text))].append(block)
    shifted_count = 0
    for block in after_doc["blocks"]:
        candidates = old_by_text[(block.page, _normalise_text(block.text))]
        if not candidates:
            continue
        previous = candidates.popleft()
        if (
            previous.font_names != block.font_names
            or abs(previous.font_size - block.font_size) > 0.5
        ):
            findings.append(
                _finding(
                    "Layout/Geometry",
                    "Low",
                    "Font styling changed",
                    f"{previous.font_names}; {previous.font_size:.1f} pt",
                    f"{block.font_names}; {block.font_size:.1f} pt",
                    before_page=previous.page,
                    after_page=block.page,
                )
            )
        for footer_term in footer_terms:
            if (
                footer_term.casefold() in block.text.casefold()
                and previous.zone == "footer"
                and block.zone != "footer"
            ):
                findings.append(
                    _finding(
                        "Header/Footer",
                        "High",
                        f"Required footer moved out of footer zone: {footer_term}",
                        previous.text[:160],
                        block.text[:160],
                        before_page=previous.page,
                        after_page=block.page,
                    )
                )
        if max(
            abs(old_value - new_value)
            for old_value, new_value in zip(previous.bbox, block.bbox)
        ) > tolerance:
            findings.append(
                _finding(
                    "Layout/Geometry",
                    "Medium",
                    "Matching text block moved",
                    previous.text[:160],
                    block.text[:160],
                    before_page=previous.page,
                    after_page=block.page,
                )
            )
            shifted_count += 1
            if shifted_count >= 20:
                break
    return findings


def classify_template(
    text: str, templates: dict[str, dict[str, Any]]
) -> tuple[str, float]:
    """Choose the configured archetype with the strongest fingerprint match."""
    normalized_text = _normalise_text(text)
    scored = []
    for template_id, template in templates.items():
        terms = template.get("fingerprint_terms", [])
        matched = sum(_normalise_text(term) in normalized_text for term in terms)
        if matched:
            scored.append((matched / len(terms), matched, template_id))
    if not scored:
        return "generic", 0.0
    confidence, _, template_id = max(scored)
    return template_id, confidence


def compare_documents(
    before_doc: dict[str, Any],
    after_doc: dict[str, Any],
    template: dict[str, Any],
) -> list[dict[str, Any]]:
    """Compare two extracted documents; deterministic checks remain authoritative."""
    findings: list[dict[str, Any]] = []
    critical_labels = set(template.get("critical_labels", []))
    old_values = before_doc["key_values"]
    new_values = after_doc["key_values"]

    for label in sorted(old_values.keys() | new_values.keys()):
        old_value, new_value = old_values.get(label), new_values.get(label)
        old_page = before_doc["key_value_pages"].get(label)
        new_page = after_doc["key_value_pages"].get(label)
        if old_value is None:
            findings.append(
                _finding(
                    "Content",
                    "High" if label in critical_labels else "Medium",
                    f"Key field added: {label.replace('_', ' ')}",
                    "",
                    new_value or "",
                    before_page=old_page,
                    after_page=new_page,
                )
            )
        elif new_value is None:
            findings.append(
                _finding(
                    "Content",
                    "High" if label in critical_labels else "Medium",
                    f"Key field missing after change: {label.replace('_', ' ')}",
                    old_value,
                    "",
                    before_page=old_page,
                    after_page=new_page,
                )
            )
        elif _normalise_text(old_value) != _normalise_text(new_value):
            numeric = (
                _number_from_value(old_value) is not None
                and _number_from_value(new_value) is not None
            )
            findings.append(
                _finding(
                    "Numeric/Formula" if numeric else "Content",
                    "High" if label in critical_labels else "Medium",
                    f"Key field changed: {label.replace('_', ' ')}",
                    old_value,
                    new_value,
                    before_page=old_page,
                    after_page=new_page,
                )
            )

    row_pattern = template.get("row_key_pattern")
    old_rows = _keyed_table_rows(before_doc, row_pattern)
    new_rows = _keyed_table_rows(after_doc, row_pattern)
    for row_key in sorted(old_rows.keys() | new_rows.keys()):
        old_entry, new_entry = old_rows.get(row_key), new_rows.get(row_key)
        old_row, old_page = old_entry if old_entry else (None, None)
        new_row, new_page = new_entry if new_entry else (None, None)
        if old_row is None:
            findings.append(
                _finding(
                    "Content",
                    "Medium",
                    f"Table row added: {row_key}",
                    "",
                    new_row or "",
                    before_page=old_page,
                    after_page=new_page,
                )
            )
        elif new_row is None:
            findings.append(
                _finding(
                    "Content",
                    "High",
                    f"Table row missing after change: {row_key}",
                    old_row,
                    "",
                    before_page=old_page,
                    after_page=new_page,
                )
            )
        elif _normalise_text(old_row) != _normalise_text(new_row):
            numeric_change = _NUMBER.findall(old_row) != _NUMBER.findall(new_row)
            findings.append(
                _finding(
                    "Numeric/Formula" if numeric_change else "Content",
                    "High" if numeric_change else "Medium",
                    f"Table row changed: {row_key}",
                    old_row[:240],
                    new_row[:240],
                    before_page=old_page,
                    after_page=new_page,
                )
            )

    old_terms = _normalise_text(before_doc["text"])
    new_terms = _normalise_text(after_doc["text"])
    footer_terms = template.get("required_footer_terms", [])
    required_terms = list(
        dict.fromkeys(template.get("required_terms", []) + footer_terms)
    )
    for required_term in required_terms:
        term = _normalise_text(required_term)
        if term in old_terms and term not in new_terms:
            findings.append(
                _finding(
                    "Header/Footer" if required_term in footer_terms else "Content",
                    "High",
                    f"Required text missing after change: {required_term}",
                    before_page=_page_for_text(before_doc, required_term),
                )
            )

    old_lines = before_doc["lines"]
    new_lines = after_doc["lines"]
    old_line_occurrences: dict[str, list[int]] = defaultdict(list)
    new_line_occurrences: dict[str, list[int]] = defaultdict(list)
    old_text_counts: Counter[str] = Counter()
    new_text_counts: Counter[str] = Counter()
    for line_index, line in enumerate(old_lines):
        if line in before_doc["key_value_lines"] or line in before_doc["table_rows"]:
            continue
        key = _normalise_text(line)
        old_line_occurrences[key].append(line_index)
        old_text_counts[key] += 1
    for line_index, line in enumerate(new_lines):
        if line in after_doc["key_value_lines"] or line in after_doc["table_rows"]:
            continue
        key = _normalise_text(line)
        new_line_occurrences[key].append(line_index)
        new_text_counts[key] += 1

    unmatched_old_indices: set[int] = set()
    unmatched_new_indices: set[int] = set()
    for key in old_text_counts.keys() | new_text_counts.keys():
        matched_count = min(old_text_counts[key], new_text_counts[key])
        unmatched_old_indices.update(old_line_occurrences[key][matched_count:])
        unmatched_new_indices.update(new_line_occurrences[key][matched_count:])

    def document_text(document: dict[str, Any]) -> str:
        return " ".join(_normalise_text(line) for line in document["lines"])

    old_document_text = document_text(before_doc)
    new_document_text = document_text(after_doc)

    def preserved_across_lines(
        line: str,
        source_text: str,
        counterpart_text: str,
    ) -> bool:
        normalized = _normalise_text(line)
        if not normalized:
            return False
        pattern = rf"(?<!\w){re.escape(normalized)}(?!\w)"
        source_count = len(re.findall(pattern, source_text))
        counterpart_count = len(re.findall(pattern, counterpart_text))
        return counterpart_count >= source_count and counterpart_count > 0

    matcher = difflib.SequenceMatcher(
        a=[_normalise_text(line) for line in old_lines],
        b=[_normalise_text(line) for line in new_lines],
        autojunk=True,
    )
    for operation, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if operation == "equal":
            continue
        old_chunk = [
            (line, before_doc["line_pages"][line_index])
            for line_index, line in enumerate(
                old_lines[old_start:old_end], start=old_start
            )
            if line_index in unmatched_old_indices
            and not preserved_across_lines(
                line,
                old_document_text,
                new_document_text,
            )
        ]
        new_chunk = [
            (line, after_doc["line_pages"][line_index])
            for line_index, line in enumerate(
                new_lines[new_start:new_end], start=new_start
            )
            if line_index in unmatched_new_indices
            and not preserved_across_lines(
                line,
                new_document_text,
                old_document_text,
            )
        ]
        if not old_chunk and not new_chunk:
            continue
        if operation == "replace" and len(old_chunk) == len(new_chunk):
            pairs = zip(old_chunk, new_chunk)
        elif old_chunk and new_chunk:
            pairs = [(old_chunk[0], new_chunk[0])]
        elif old_chunk:
            pairs = [(line, "") for line in old_chunk]
        else:
            pairs = [("", line) for line in new_chunk]
        for old_item, new_item in pairs:
            old_line, old_page = old_item if old_item else ("", None)
            new_line, new_page = new_item if new_item else ("", None)
            if _normalise_text(old_line) == _normalise_text(new_line):
                continue
            critical = bool(
                re.search(r"\b(balance|total|amount|interest|rate|due date)\b", old_line + " " + new_line, re.I)
            )
            findings.append(
                _finding(
                    "Content",
                    "High" if critical else "Low",
                    "Report text changed",
                    old_line[:240],
                    new_line[:240],
                    before_page=old_page,
                    after_page=new_page,
                )
            )

    findings.extend(_check_balance_rules(before_doc, after_doc, template))
    findings.extend(
        _layout_findings(
            before_doc,
            after_doc,
            float(template.get("layout_tolerance_pt", 12)),
            template.get("required_footer_terms", []),
        )
    )
    return findings
