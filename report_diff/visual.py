"""Render PDF pages with the regions associated with a finding highlighted."""

from __future__ import annotations

import re
from typing import Any, Literal

import pymupdf as fitz

PageSide = Literal["before", "after"]


def _normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _finding_terms(finding: dict[str, Any], side: PageSide) -> list[str]:
    title = str(finding.get("title", ""))
    source_text = str(finding.get(side, "")).strip()
    terms: list[str] = []

    if title.startswith("Key field ") and ": " in title:
        field_label = title.split(": ", 1)[1].replace("_", " ")
        if len(_normalise_text(field_label)) >= 4:
            terms.append(field_label)
    if title.startswith("Required text missing after change: "):
        terms.append(title.removeprefix("Required text missing after change: "))
    if title.startswith("Required footer moved out of footer zone: "):
        terms.append(title.removeprefix("Required footer moved out of footer zone: "))
    if title == "Text blocks overlap":
        terms.extend(part.strip() for part in source_text.split(" / "))
    if source_text:
        terms.append(source_text)
    if finding.get("category") == "Numeric/Formula":
        reported_value = re.search(r"\breported\s+([^;]+)", source_text, re.IGNORECASE)
        if reported_value:
            terms.append(reported_value.group(1).strip().rstrip("."))

    unique_terms: list[str] = []
    seen: set[str] = set()
    for term in terms:
        normalized = _normalise_text(term)
        if len(normalized) >= 2 and normalized not in seen:
            seen.add(normalized)
            unique_terms.append(term)
    return unique_terms


def _style_change_lines(
    page_lines: list[dict[str, Any]],
    counterpart_lines: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    counterpart_by_text: dict[str, list[dict[str, Any]]] = {}
    for line in counterpart_lines:
        counterpart_by_text.setdefault(_normalise_text(line["text"]), []).append(line)

    changed_lines = []
    for line in page_lines:
        matching_lines = counterpart_by_text.get(_normalise_text(line["text"]), [])
        if any(
            line["font_names"] != matching["font_names"]
            or abs(line["font_size"] - matching["font_size"]) > 0.5
            for matching in matching_lines
        ):
            changed_lines.append(line)
    return changed_lines


def _highlight_regions(
    page_lines: list[dict[str, Any]],
    finding: dict[str, Any],
    side: PageSide,
    counterpart_lines: list[dict[str, Any]],
) -> tuple[list[fitz.Rect], str]:
    title = str(finding.get("title", ""))

    if title == "Font styling changed":
        changed_lines = _style_change_lines(page_lines, counterpart_lines)
        return [fitz.Rect(*line["bbox"]) for line in changed_lines], "text"

    if title.startswith("Text content margins shifted"):
        if page_lines:
            bounds = fitz.Rect(
                min(line["bbox"][0] for line in page_lines),
                min(line["bbox"][1] for line in page_lines),
                max(line["bbox"][2] for line in page_lines),
                max(line["bbox"][3] for line in page_lines),
            )
            return [bounds], "content"

    if title == "Page count changed" or re.fullmatch(
        r"Page \d+ dimensions changed", title
    ):
        return [], "page"

    if title == "Report text changed":
        source_text = _normalise_text(str(finding.get(side, "")))
        if source_text:
            counterpart_text = _normalise_text(
                " ".join(line["text"] for line in counterpart_lines)
            )
            if re.search(
                rf"(?<!\w){re.escape(source_text)}(?!\w)",
                counterpart_text,
            ):
                return [], "none"

    terms = _finding_terms(finding, side)
    if title == "Text blocks overlap":
        matched_lines = []
        for term in terms[:-1]:
            normalized_term = _normalise_text(term)
            matched_lines.extend(
                line
                for line in page_lines
                if normalized_term in _normalise_text(line["text"])
            )
        unique_lines = {
            tuple(line["bbox"]): line for line in matched_lines
        }.values()
        regions = [fitz.Rect(*line["bbox"]) for line in unique_lines]
        if regions:
            return regions, "text"

    for term in terms:
        normalized_term = _normalise_text(term)
        matching_lines = [
            line
            for line in page_lines
            if normalized_term in _normalise_text(line["text"])
            or (
                len(_normalise_text(line["text"])) >= 10
                and _normalise_text(line["text"]) in normalized_term
            )
        ]
        if matching_lines:
            return [fitz.Rect(*line["bbox"]) for line in matching_lines], "text"
    return [], "none"


def render_finding_page(
    pdf_bytes: bytes,
    document_ir: dict[str, Any],
    finding: dict[str, Any],
    side: PageSide,
    counterpart_ir: dict[str, Any],
) -> tuple[bytes, str, int]:
    """Render a referenced page and return its PNG, highlight kind, and region count."""
    page_number = finding.get(f"{side}_page")
    if not isinstance(page_number, int):
        raise ValueError(f"The finding has no {side} page reference.")
    if page_number < 1 or page_number > document_ir["page_count"]:
        raise ValueError(f"The finding references an invalid {side} page.")

    page_lines = document_ir["pages"][page_number - 1]["lines"]
    counterpart_page_number = finding.get(
        "after_page" if side == "before" else "before_page"
    )
    if str(finding.get("title", "")) == "Report text changed":
        counterpart_lines = [
            line for page in counterpart_ir["pages"] for line in page["lines"]
        ]
    else:
        counterpart_lines = (
            counterpart_ir["pages"][counterpart_page_number - 1]["lines"]
            if isinstance(counterpart_page_number, int)
            and 1 <= counterpart_page_number <= counterpart_ir["page_count"]
            else []
        )

    with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
        if page_number > document.page_count:
            raise ValueError(f"The finding references an invalid {side} PDF page.")
        page = document[page_number - 1]
        regions, highlight_kind = _highlight_regions(
            page_lines, finding, side, counterpart_lines
        )
        if highlight_kind == "page":
            regions = [page.rect + (5, 5, -5, -5)]
        elif highlight_kind == "content":
            regions = [regions[0] + (-3, -3, 3, 3)]

        for region in regions:
            page.draw_rect(
                region,
                color=(0.8, 0.16, 0.08),
                fill=(1.0, 0.82, 0.12),
                fill_opacity=0.28,
                width=1.5,
                overlay=True,
            )
        pixmap = page.get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False)
        image_bytes = pixmap.tobytes("png")

    if not regions:
        highlight_kind = "none"
    return image_bytes, highlight_kind, len(regions)
