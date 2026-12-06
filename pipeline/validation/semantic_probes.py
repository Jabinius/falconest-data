from __future__ import annotations

import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from pypdf import PdfReader


TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return TOKEN_RE.findall(normalized)


def _block_text(block: dict[str, Any]) -> str:
    for key in ("text", "latex", "markdown"):
        value = block.get(key)
        if isinstance(value, str) and value.strip():
            return value
    # Native PDF adapters represent structured tables as cell matrices rather
    # than duplicating every cell into ``text``/``markdown``.  The coverage
    # probe must count those cells as extracted text; otherwise a perfectly
    # populated table is misclassified as a severe native-text omission.
    table = block.get("table")
    if isinstance(table, dict):
        cells = table.get("cells")
        if isinstance(cells, list):
            values: list[str] = []
            for row in cells:
                if not isinstance(row, list):
                    continue
                values.extend(
                    str(cell).strip()
                    for cell in row
                    if str(cell or "").strip()
                )
            if values:
                return "\n".join(values)
    return ""


def _counter_recall(reference: list[str], candidate: list[str]) -> float | None:
    if not reference:
        return None
    reference_counts = Counter(reference)
    candidate_counts = Counter(candidate)
    overlap = sum(
        min(count, candidate_counts.get(token, 0))
        for token, count in reference_counts.items()
    )
    return overlap / sum(reference_counts.values())


def _normalized_contains(haystack: str, needle: str) -> bool:
    compact_haystack = " ".join(_tokens(haystack))
    compact_needle = " ".join(_tokens(needle))
    return bool(compact_needle) and compact_needle in compact_haystack


def _object_layer_values(document: dict[str, Any]) -> tuple[list[str], list[str]]:
    layer = document.get("pdf_object_layer")
    if not isinstance(layer, dict):
        return [], []
    form_values: list[str] = []
    acroform = layer.get("acroform")
    if isinstance(acroform, dict):
        for field in acroform.get("fields", []):
            if not isinstance(field, dict):
                continue
            if str(field.get("field_type") or "") == "/Sig":
                continue
            value = field.get("value")
            if value is None:
                value = field.get("/V")
            if isinstance(value, dict):
                continue
            values = value if isinstance(value, list) else [value]
            for item in values:
                rendered = str(item or "").strip()
                if rendered and rendered not in {"/Off", "Off"}:
                    form_values.append(rendered)
    annotation_contents: list[str] = []
    for page in layer.get("annotations", []):
        if not isinstance(page, dict):
            continue
        for item in page.get("items", []):
            if not isinstance(item, dict):
                continue
            rendered = str(item.get("contents") or "").strip()
            if rendered:
                annotation_contents.append(rendered)
    return form_values, annotation_contents


def probe_pdf_semantic_risks(
    source: Path,
    document: dict[str, Any],
) -> dict[str, Any]:
    """Find high-confidence omissions without treating native extraction as Gold.

    The probe can require review, but it never replaces recognized content and never
    uses benchmark labels. Native text is only a born-digital coverage anchor.
    """

    try:
        reader = PdfReader(str(source), strict=False)
    except Exception as exc:
        return {
            "schema_version": "pdf-semantic-risk-probes-v1",
            "gold_used": False,
            "content_replaced": False,
            "status": "NEEDS_REVIEW",
            "critical_count": 0,
            "warning_count": 1,
            "critical": [],
            "warnings": [
                {
                    "code": "pdf_probe_unavailable",
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            ],
            "page_anchors": [],
            "claim_boundary": (
                "The probe could not inspect this PDF; no semantic accuracy claim is made."
            ),
        }
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    output_by_page: dict[int, str] = {}
    for block in blocks:
        page = block.get("page")
        if not isinstance(page, int):
            continue
        output_by_page[page] = "\n".join(
            part for part in (output_by_page.get(page, ""), _block_text(block)) if part
        )

    critical: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    page_anchors: list[dict[str, Any]] = []
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            source_text = page.extract_text() or ""
        except Exception as exc:  # pragma: no cover - damaged PDFs vary by parser
            warnings.append(
                {
                    "code": "native_text_anchor_unavailable",
                    "page": page_number,
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        reference = _tokens(source_text)
        candidate = _tokens(output_by_page.get(page_number, ""))
        recall = _counter_recall(reference, candidate)
        page_anchors.append(
            {
                "page": page_number,
                "source_tokens": len(reference),
                "output_tokens": len(candidate),
                "native_token_recall": recall,
            }
        )
        if len(reference) >= 5 and not candidate:
            critical.append(
                {
                    "code": "editable_page_text_missing",
                    "page": page_number,
                    "source_tokens": len(reference),
                }
            )
        elif (
            len(reference) >= 20
            and recall is not None
            and recall < 0.5
            and len(candidate) < len(reference) * 0.5
        ):
            critical.append(
                {
                    "code": "native_text_anchor_severe_omission",
                    "page": page_number,
                    "source_tokens": len(reference),
                    "output_tokens": len(candidate),
                    "native_token_recall": recall,
                }
            )

    all_output = "\n".join(_block_text(block) for block in blocks)
    form_values, annotation_contents = _object_layer_values(document)
    for value in form_values:
        if not _normalized_contains(all_output, value):
            critical.append(
                {
                    "code": "populated_form_value_missing",
                    "value_preview": value[:120],
                }
            )
    for value in annotation_contents:
        if not _normalized_contains(all_output, value):
            critical.append(
                {
                    "code": "annotation_content_missing",
                    "value_preview": value[:120],
                }
            )

    layer = document.get("pdf_object_layer")
    if isinstance(layer, dict):
        if bool(layer.get("xfa_present")):
            warnings.append(
                {
                    "code": "xfa_behavior_unverified",
                    "detail": "XFA presence is preserved as metadata; behavior is not reproduced.",
                }
            )
        if bool(layer.get("structure_tree_present")):
            warnings.append(
                {
                    "code": "structure_tree_semantics_unverified",
                    "detail": "Tag-tree presence is preserved; semantic reading order is not proved.",
                }
            )

    supplement_blocks = [
        block
        for block in blocks
        if block.get("semantic_role") == "native_text_coverage_supplement"
    ]
    if supplement_blocks:
        warnings.append(
            {
                "code": "native_text_coverage_supplement_requires_review",
                "pages": sorted(
                    {
                        int(block["page"])
                        for block in supplement_blocks
                        if isinstance(block.get("page"), int)
                    }
                ),
                "detail": (
                    "Native text reduced omission without replacing the primary output; "
                    "duplication and reading order remain reviewable."
                ),
            }
        )

    formula_supplements = [
        block
        for block in blocks
        if block.get("semantic_role") == "formula_specialist_supplement"
    ]
    if formula_supplements:
        warnings.append(
            {
                "code": "formula_specialist_supplements_require_review",
                "blocks": len(formula_supplements),
                "pages": len(
                    {
                        int(block["page"])
                        for block in formula_supplements
                        if isinstance(block.get("page"), int)
                    }
                ),
                "detail": (
                    "Formula candidates were appended without replacing primary blocks; "
                    "KaTeX, source-crop and semantic review gates still apply."
                ),
            }
        )
    route = document.get("conversion_route")
    if (
        isinstance(route, dict)
        and route.get("formula_specialist_requested") is True
        and route.get("formula_specialist_completed") is not True
    ):
        warnings.append(
            {
                "code": "formula_specialist_unavailable",
                "detail": str(route.get("formula_specialist_error") or "unknown error"),
            }
        )
    if isinstance(route, dict):
        scan_profile = route.get("scan_profile")
        scan_ratio = (
            float(scan_profile.get("scan_page_ratio") or 0.0)
            if isinstance(scan_profile, dict)
            else 0.0
        )
        if route.get("page_fusion_completed") is True:
            warnings.append(
                {
                    "code": "scan_page_fusion_requires_review",
                    "scan_page_ratio": scan_ratio,
                    "pages": route.get("page_fusion_pages", []),
                    "detail": (
                        "Paddle blocks replaced primary blocks only on scan-candidate pages; "
                        "page classification, OCR semantics and cross-page order remain unproved."
                    ),
                }
            )
        elif route.get("scan_specialist_completed") is True:
            warnings.append(
                {
                    "code": "scan_document_ocr_requires_review",
                    "scan_page_ratio": scan_ratio,
                    "detail": (
                        "Whole-document OCR restored editable candidates for a mostly scanned "
                        "PDF; reading order, key-value links, tables, formulas and image meaning "
                        "remain unproved."
                    ),
                }
            )
        elif route.get("scan_specialist_requested") is True:
            critical.append(
                {
                    "code": "scan_pages_without_full_ocr",
                    "scan_page_ratio": scan_ratio,
                    "detail": str(
                        route.get("scan_specialist_error")
                        or "scan specialist returned no result"
                    ),
                }
            )
        elif 0.0 < scan_ratio < float(
            route.get("whole_document_paddle_threshold") or 0.8
        ) and route.get("policy", "").startswith("native-text-profile"):
            warnings.append(
                {
                    "code": "mixed_scan_document_requires_page_level_fusion",
                    "scan_page_ratio": scan_ratio,
                    "detail": (
                        "The document contains some low-native-text pages but did not cross the "
                        "whole-document OCR threshold; page-level OCR fusion is not implemented."
                    ),
                }
            )

    facsimile = document.get("facsimile")
    if document.get("recognition", {}).get("framework") == "resilient-local-pdf":
        facsimile_pages = (
            facsimile.get("pages", []) if isinstance(facsimile, dict) else []
        )
        expected_pages = int(document.get("source", {}).get("page_count") or 0)
        if len(facsimile_pages) != expected_pages:
            critical.append(
                {
                    "code": "facsimile_page_coverage_incomplete",
                    "expected": expected_pages,
                    "observed": len(facsimile_pages),
                }
            )

    return {
        "schema_version": "pdf-semantic-risk-probes-v1",
        "gold_used": False,
        "content_replaced": False,
        "status": "NEEDS_REVIEW" if critical or warnings else "PASS",
        "critical_count": len(critical),
        "warning_count": len(warnings),
        "critical": critical,
        "warnings": warnings,
        "page_anchors": page_anchors,
        "claim_boundary": (
            "Native PDF text is a coverage anchor, not semantic Gold. PASS cannot prove "
            "correct reading order, formulas, tables, image meaning, or visual equivalence."
        ),
    }
