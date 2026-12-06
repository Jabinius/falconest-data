from __future__ import annotations

import re
import math
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.util import sha256_file
from pipeline.normalize.formula_syntax import (
    formula_renderability_risks,
    repair_formula_syntax,
)


REGION_EXECUTION_POLICY_VERSION = "pdf-region-execution-v1"
REGION_SPECIALISTS = {
    "formula-candidate": "formula-recognition",
    "tiny-text-candidate": "high-dpi-text-ocr",
    "table-line-envelope": "table-topology",
    "left-column-candidate": "layout-reading-order",
    "right-column-candidate": "layout-reading-order",
}
FULL_PAGE_OCR_RISKS = {
    "scan_or_missing_text_layer",
    "dense_tiny_raster",
}
PAGE_AUDIT_RISKS = {"text_extractor_disagreement"}


def _valid_bbox(value: object, *, width: float, height: float) -> list[float] | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        left, bottom, right, top = (float(item) for item in value)
    except (TypeError, ValueError):
        return None
    left, right = max(0.0, left), min(width, right)
    bottom, top = max(0.0, bottom), min(height, top)
    if left >= right or bottom >= top:
        return None
    return [left, bottom, right, top]


def _bbox_intersection(left: list[float], right: list[float]) -> list[float] | None:
    value = [
        max(left[0], right[0]),
        max(left[1], right[1]),
        min(left[2], right[2]),
        min(left[3], right[3]),
    ]
    return value if value[0] < value[2] and value[1] < value[3] else None


def _bbox_area(bbox: list[float]) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def build_region_execution_plan(
    profile: dict[str, Any],
    *,
    max_region_jobs_per_page: int = 12,
) -> dict[str, Any]:
    """Separate whole-page recovery from local semantic/layout specialist work."""
    page_jobs: list[dict[str, Any]] = []
    page_audits: list[dict[str, Any]] = []
    region_jobs: list[dict[str, Any]] = []
    deferred_jobs: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    role_counts: Counter[str] = Counter()

    for page in profile.get("pages", []):
        if not isinstance(page, dict):
            continue
        page_number = int(page.get("page") or 0)
        width = float(page.get("width") or 0)
        height = float(page.get("height") or 0)
        if page_number < 1 or width <= 0 or height <= 0:
            continue
        risks = page.get("risks") if isinstance(page.get("risks"), dict) else {}
        full_reasons = sorted(name for name in FULL_PAGE_OCR_RISKS if risks.get(name))
        if full_reasons:
            page_jobs.append(
                {
                    "page": page_number,
                    "action": "full-page-ocr",
                    "specialist": "high-dpi-page-ocr",
                    "reasons": full_reasons,
                    "gold_used": False,
                }
            )
            continue
        audit_reasons = sorted(name for name in PAGE_AUDIT_RISKS if risks.get(name))
        if audit_reasons:
            page_audits.append(
                {
                    "page": page_number,
                    "action": "dual-extractor-layout-audit",
                    "reasons": audit_reasons,
                    "gold_used": False,
                }
            )

        candidates: list[dict[str, Any]] = []
        seen: set[tuple[str, tuple[float, ...]]] = set()
        for region in page.get("candidate_regions", []):
            if not isinstance(region, dict):
                continue
            role = str(region.get("role") or "")
            specialist = REGION_SPECIALISTS.get(role)
            bbox = _valid_bbox(region.get("bbox"), width=width, height=height)
            if not specialist or bbox is None:
                continue
            key = (role, tuple(round(value, 3) for value in bbox))
            if key in seen:
                continue
            seen.add(key)
            area_ratio = (
                (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
                / max(1.0, width * height)
            )
            candidates.append(
                {
                    "page": page_number,
                    "role": role,
                    "specialist": specialist,
                    "bbox_pdf": bbox,
                    "area_ratio": area_ratio,
                    "source_object_count": int(region.get("object_count") or 0),
                    "gold_used": False,
                }
            )
        priority = {
            "table-line-envelope": 0,
            "formula-candidate": 1,
            "tiny-text-candidate": 2,
            "left-column-candidate": 3,
            "right-column-candidate": 3,
        }
        candidates.sort(
            key=lambda job: (
                priority.get(str(job["role"]), 9),
                -float(job["area_ratio"]),
                tuple(job["bbox_pdf"]),
            )
        )
        selected = candidates[:max_region_jobs_per_page]
        deferred = candidates[max_region_jobs_per_page:]
        for index, job in enumerate(selected, 1):
            job["job_id"] = f"p{page_number:04d}-{job['role']}-{index:02d}"
            role_counts[str(job["role"])] += 1
        for job in deferred:
            job["deferred_reason"] = "per-page-region-job-cap"
        region_jobs.extend(selected)
        deferred_jobs.extend(deferred)

        structural_risks = {
            "tiny_text": "tiny-text-candidate",
            "table_structure": "table-line-envelope",
            "multi_column_order": "left-column-candidate",
            "formula_structure": "formula-candidate",
        }
        available_roles = {str(job["role"]) for job in candidates}
        missing = [
            risk
            for risk, expected_role in structural_risks.items()
            if risks.get(risk) and expected_role not in available_roles
        ]
        if missing:
            unresolved.append(
                {
                    "page": page_number,
                    "risks": missing,
                    "reason": "risk-without-valid-local-region",
                }
            )

    represented_area = sum(float(job["area_ratio"]) for job in region_jobs)
    pages = int(profile.get("page_count") or len(profile.get("pages", [])))
    return {
        "schema_version": "falconest-pdf-region-execution-plan-1.0",
        "policy_version": REGION_EXECUTION_POLICY_VERSION,
        "source_pdf": profile.get("source_pdf"),
        "source_sha256": profile.get("source_sha256"),
        "page_count": pages,
        "full_page_ocr_jobs": page_jobs,
        "page_audit_jobs": page_audits,
        "region_jobs": region_jobs,
        "deferred_region_jobs": deferred_jobs,
        "unresolved_risks": unresolved,
        "summary": {
            "full_page_ocr_pages": len(page_jobs),
            "page_audit_pages": len(page_audits),
            "region_jobs": len(region_jobs),
            "deferred_region_jobs": len(deferred_jobs),
            "region_roles": dict(sorted(role_counts.items())),
            "equivalent_full_page_area": represented_area,
            "equivalent_full_page_area_ratio": represented_area / max(1, pages),
            "gold_used": False,
        },
        "claim_boundary": (
            "This Gold-free plan proves only which source regions would be rendered and "
            "which specialist would receive them. It does not prove OCR correctness, "
            "semantic equivalence, reading order or successful fusion."
        ),
    }


def _document_block_bbox_to_pdf(
    block: dict[str, Any], *, page_width: float, page_height: float, padding: float = 6.0
) -> list[float] | None:
    bbox = block.get("bbox")
    provenance = block.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {}
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        values = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None
    source_width = float(provenance.get("source_page_width") or 0)
    source_height = float(provenance.get("source_page_height") or 0)
    if source_width > 0 and source_height > 0:
        left = values[0] / source_width * page_width
        right = values[2] / source_width * page_width
        bottom = page_height - values[3] / source_height * page_height
        top = page_height - values[1] / source_height * page_height
        values = [left, bottom, right, top]
    return _valid_bbox(
        [
            values[0] - padding,
            values[1] - padding,
            values[2] + padding,
            values[3] + padding,
        ],
        width=page_width,
        height=page_height,
    )


def _formula_visual_length(latex: str) -> float:
    command_count = len(re.findall(r"\\[A-Za-z]+", latex))
    literal_count = len(re.findall(r"[A-Za-z0-9]+|[^\s\\{}_$^]", latex))
    blank_count = sum(len(match) for match in re.findall(r"_+", latex))
    return max(8.0, literal_count + command_count * 0.8 + blank_count)


def _markup_visual_length(value: str) -> float:
    total = 0.0
    cursor = 0
    for match in re.finditer(r"\$([^$]+)\$", value):
        plain = value[cursor : match.start()]
        total += len(re.sub(r"\s+", "", plain)) + len(re.findall(r"\s+", plain)) * 0.4
        total += _formula_visual_length(match.group(1))
        cursor = match.end()
    plain = value[cursor:]
    total += len(re.sub(r"\s+", "", plain)) + len(re.findall(r"\s+", plain)) * 0.4
    return max(1.0, total)


def _inline_formula_subregion_bbox(
    block: dict[str, Any], latex: str
) -> tuple[list[float], dict[str, Any]] | None:
    bbox = block.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    markup = str(block.get("markdown") or block.get("text") or "")
    offset = markup.find(latex)
    if offset < 0:
        return None
    try:
        left, top, right, bottom = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return None
    total_visual = _markup_visual_length(markup)
    prefix_visual = _markup_visual_length(markup[:offset])
    formula_visual = _formula_visual_length(latex)
    aspect = width / max(1.0, height)
    # A rendered text line carries roughly 9.5 visible glyph units per block
    # width/height aspect unit in the observed Paddle document coordinate system.
    # The larger capacity is deliberately conservative so an early inline formula
    # is not shifted right and clipped when a paragraph spans several lines.
    line_count = max(1, min(20, math.ceil(total_visual / max(1.0, aspect * 9.5))))
    line_capacity = total_visual / line_count
    line_index = min(line_count - 1, int(prefix_visual // max(1.0, line_capacity)))
    column_fraction = (prefix_visual % max(1.0, line_capacity)) / max(
        1.0, line_capacity
    )
    raw_formula_fraction = formula_visual / max(1.0, line_capacity)
    blank_underline = "\\underline" in latex and bool(re.search(r"_{3,}", latex))
    formula_fraction = min(0.60, max(0.06, raw_formula_fraction / 3.0))
    if blank_underline:
        formula_fraction = max(0.20, formula_fraction)
    left_padding_fraction = 0.07 if blank_underline else 0.04
    line_height = height / line_count
    subregion = [
        max(left, left + width * column_fraction - width * left_padding_fraction),
        max(top, top + line_height * line_index - line_height * 0.20),
        min(right, left + width * (column_fraction + formula_fraction)),
        min(bottom, top + line_height * (line_index + 1) + line_height * 0.12),
    ]
    if subregion[0] >= subregion[2] or subregion[1] >= subregion[3]:
        return None
    return subregion, {
        "strategy": "inline-visible-character-layout-v1",
        "line_count_estimate": line_count,
        "line_index": line_index,
        "column_fraction": column_fraction,
        "formula_fraction": formula_fraction,
    }


def _table_formula_subregion_bbox(
    block: dict[str, Any], candidate: dict[str, Any]
) -> tuple[list[float], dict[str, Any]] | None:
    bbox = block.get("bbox")
    table = block.get("table") if isinstance(block.get("table"), dict) else {}
    cells = table.get("cells", [])
    if not isinstance(bbox, list) or len(bbox) != 4 or not isinstance(cells, list):
        return None
    row = candidate.get("row")
    column = candidate.get("column")
    if not isinstance(row, int) or not isinstance(column, int):
        return None
    rows = len(cells)
    columns = max(
        (len(item) for item in cells if isinstance(item, list)),
        default=0,
    )
    if rows <= 0 or columns <= 0 or row >= rows or column >= columns:
        return None
    try:
        left, top, right, bottom = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return None
    subregion = [
        max(left, left + width * column / columns - width * 0.06),
        max(top, top + height * row / rows - height * 0.10),
        min(right, left + width * (column + 1) / columns + width * 0.10),
        min(bottom, top + height * (row + 1) / rows + height * 0.10),
    ]
    return subregion, {
        "strategy": "table-grid-cell-v1",
        "row": row,
        "column": column,
        "rows": rows,
        "columns": columns,
    }


def _formula_subregion_bbox(
    block: dict[str, Any], formula_candidates: list[dict[str, Any]]
) -> tuple[list[float], list[dict[str, Any]]] | None:
    regions: list[list[float]] = []
    audits: list[dict[str, Any]] = []
    for candidate in formula_candidates:
        kind = candidate.get("kind")
        located = (
            _inline_formula_subregion_bbox(block, str(candidate.get("latex") or ""))
            if kind == "inline"
            else _table_formula_subregion_bbox(block, candidate)
            if kind == "table-cell"
            else None
        )
        if located is None:
            return None
        region, audit = located
        regions.append(region)
        audits.append(audit)
    if not regions:
        return None
    return [
        min(region[0] for region in regions),
        min(region[1] for region in regions),
        max(region[2] for region in regions),
        max(region[3] for region in regions),
    ], audits


def build_document_residual_plan(
    document: dict[str, Any],
    risk_profile: dict[str, Any],
    *,
    max_jobs: int = 64,
    formula_validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select post-normalization defects, not every pre-recognition risk candidate."""
    validation_issues_by_latex: dict[str, set[str]] = {}
    matched_validation_latex: set[str] = set()
    if isinstance(formula_validation, dict):
        formulas = formula_validation.get("formulas", [])
        katex_failures = {
            str(item.get("id") or "")
            for item in formula_validation.get("katex", [])
            if isinstance(item, dict) and not item.get("ok")
        }
        for formula in formulas if isinstance(formulas, list) else []:
            if not isinstance(formula, dict):
                continue
            latex = str(formula.get("latex") or "").strip()
            if not latex:
                continue
            issues = set(formula_renderability_risks(latex))
            if str(formula.get("id") or "") in katex_failures:
                issues.add("katex-render-failure")
            if issues:
                validation_issues_by_latex.setdefault(latex, set()).update(issues)
    page_sizes = {
        int(page.get("page") or 0): (
            float(page.get("width") or 0),
            float(page.get("height") or 0),
        )
        for page in risk_profile.get("pages", [])
        if isinstance(page, dict)
    }
    candidates: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    document_blocks = [
        block for block in document.get("blocks", []) if isinstance(block, dict)
    ]
    for block in document_blocks:
        if not isinstance(block, dict) or block.get("suppressed"):
            continue
        block_type = str(block.get("type") or "")
        reasons: list[str] = []
        role = ""
        specialist = ""
        formula_candidates: list[dict[str, Any]] = []
        if block_type == "formula":
            latex = str(block.get("latex") or "").strip()
            reasons = sorted(
                set(formula_renderability_risks(latex))
                | validation_issues_by_latex.get(latex, set())
            )
            if reasons:
                role = "residual-formula"
                specialist = "formula-recognition"
                formula_candidates.append(
                    {"kind": "display", "index": 0, "latex": latex, "reasons": reasons}
                )
                if latex in validation_issues_by_latex:
                    matched_validation_latex.add(latex)
        elif block_type == "image":
            image = block.get("image") if isinstance(block.get("image"), dict) else {}
            description = str(
                block.get("description")
                or image.get("alt")
                or image.get("caption")
                or ""
            ).strip()
            normalized_description = re.sub(
                r"[^a-z0-9]+", "", description.casefold()
            )
            placeholder_description = bool(
                re.fullmatch(r"(?:image|figure|chart)(?:on)?page\d*", normalized_description)
            )
            if not description or placeholder_description:
                reasons = ["missing-image-semantic-description"]
                role = "residual-image-semantics"
                specialist = "local-vision-description"
        elif block_type == "table":
            table = block.get("table") if isinstance(block.get("table"), dict) else {}
            cells = table.get("cells")
            if not isinstance(cells, list) or not cells:
                reasons = ["missing-table-cell-topology"]
                role = "residual-table-topology"
                specialist = "table-structure-recognition"
        if block_type != "formula":
            inline_formulas = block.get("inline_formulas", [])
            if isinstance(inline_formulas, list):
                for index, value in enumerate(inline_formulas):
                    latex = str(value or "").strip()
                    inline_reasons = sorted(
                        set(formula_renderability_risks(latex))
                        | validation_issues_by_latex.get(latex, set())
                    )
                    if not inline_reasons:
                        continue
                    formula_candidates.append(
                        {
                            "kind": "inline",
                            "index": index,
                            "latex": latex,
                            "reasons": inline_reasons,
                        }
                    )
                    if latex in validation_issues_by_latex:
                        matched_validation_latex.add(latex)
            if block_type == "table":
                table = block.get("table") if isinstance(block.get("table"), dict) else {}
                cells = table.get("cells", [])
                table_cells: list[tuple[int, int | None, int | None, str]] = []
                for cell_index, cell in enumerate(cells if isinstance(cells, list) else []):
                    if isinstance(cell, dict):
                        table_cells.append(
                            (
                                cell_index,
                                cell.get("row"),
                                cell.get("column"),
                                str(cell.get("text") or ""),
                            )
                        )
                    elif isinstance(cell, list):
                        for column, text in enumerate(cell):
                            table_cells.append((cell_index, cell_index, column, str(text or "")))
                for cell_index, row, column, cell_text in table_cells:
                    for latex, validation_reasons in validation_issues_by_latex.items():
                        if latex not in cell_text:
                            continue
                        formula_candidates.append(
                            {
                                "kind": "table-cell",
                                "index": cell_index,
                                "row": row,
                                "column": column,
                                "latex": latex,
                                "reasons": sorted(validation_reasons),
                            }
                        )
                        matched_validation_latex.add(latex)
            if formula_candidates:
                reasons = sorted(
                    {
                        f"inline-formula[{candidate['index']}]:{issue}"
                        for candidate in formula_candidates
                        for issue in candidate["reasons"]
                    }
                )
                role = "residual-formula"
                specialist = "formula-recognition"
        if not reasons:
            continue
        page_number = int(block.get("page") or 0)
        page_width, page_height = page_sizes.get(page_number, (0.0, 0.0))
        crop_block = block
        formula_subregion = (
            _formula_subregion_bbox(block, formula_candidates)
            if role == "residual-formula"
            else None
        )
        if formula_subregion is not None:
            formula_bbox, formula_bbox_audit = formula_subregion
            crop_block = {**block, "bbox": formula_bbox}
        else:
            formula_bbox = None
            formula_bbox_audit = []
        bbox = _document_block_bbox_to_pdf(
            crop_block,
            page_width=page_width,
            page_height=page_height,
            padding=2.0 if formula_subregion is not None else 6.0,
        ) if page_width > 0 and page_height > 0 else None
        if bbox is None:
            unresolved.append(
                {
                    "block_id": block.get("id"),
                    "page": page_number,
                    "role": role,
                    "reasons": reasons,
                    "reason": "missing-or-unmappable-block-bbox",
                }
            )
            continue
        excluded_text_regions: list[dict[str, Any]] = []
        if role == "residual-image-semantics":
            for other in document_blocks:
                if (
                    other is block
                    or other.get("suppressed")
                    or other.get("type") == "image"
                    or int(other.get("page") or 0) != page_number
                ):
                    continue
                narration = other.get("natural_language")
                text = str(
                    other.get("text")
                    or other.get("markdown")
                    or (narration.get("text") if isinstance(narration, dict) else "")
                    or ""
                ).strip()
                normalized_length = len(re.sub(r"\s+", "", text))
                if normalized_length < 12:
                    continue
                other_bbox = _document_block_bbox_to_pdf(
                    other,
                    page_width=page_width,
                    page_height=page_height,
                    padding=0.0,
                )
                if other_bbox is None:
                    continue
                intersection = _bbox_intersection(bbox, other_bbox)
                coverage = (
                    _bbox_area(intersection) / max(1.0, _bbox_area(other_bbox))
                    if intersection is not None
                    else 0.0
                )
                if coverage < 0.8:
                    continue
                excluded_text_regions.append(
                    {
                        "block_id": str(other.get("id") or ""),
                        "bbox_pdf": other_bbox,
                        "overlap_coverage": coverage,
                        "text_length": normalized_length,
                        "reason": "already-extracted-text-inside-image-region",
                    }
                )
        area_ratio = (
            (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            / max(1.0, page_width * page_height)
        )
        stable_block_id = re.sub(
            r"[^A-Za-z0-9_.-]+", "-", str(block.get("id") or "")
        ).strip("-") or f"candidate-{len(candidates) + 1:03d}"
        candidate = {
                "job_id": f"p{page_number:04d}-{role}-{stable_block_id}",
                "page": page_number,
                "block_id": str(block.get("id") or ""),
                "role": role,
                "specialist": specialist,
                "bbox_pdf": bbox,
                "area_ratio": area_ratio,
                "reasons": reasons,
                "selection_policy": "post-normalization-residual-only",
                "automatic_replacement_allowed": False,
                "gold_used": False,
            }
        if excluded_text_regions:
            candidate["excluded_text_regions"] = excluded_text_regions
            candidate["specialist_input_policy"] = "mask-already-extracted-long-text"
        if formula_candidates:
            candidate["formula_candidates"] = formula_candidates
            deterministic_candidates: list[dict[str, Any]] = []
            for formula_candidate in formula_candidates:
                source_latex = str(formula_candidate.get("latex") or "")
                repaired_latex, transforms = repair_formula_syntax(source_latex)
                if transforms and repaired_latex != source_latex:
                    deterministic_candidates.append(
                        {
                            "kind": formula_candidate.get("kind"),
                            "index": formula_candidate.get("index"),
                            "source_latex": source_latex,
                            "candidate_latex": repaired_latex,
                            "transforms": transforms,
                            "semantic_content_added": False,
                            "automatic_selection": False,
                        }
                    )
            candidate["specialist_order"] = (
                ["deterministic-formula-syntax-repair", "formula-recognition"]
                if deterministic_candidates
                else ["formula-recognition"]
            )
            if deterministic_candidates:
                candidate["deterministic_formula_candidates"] = deterministic_candidates
            candidate["formula_crop_strategy"] = (
                "subregion" if formula_bbox is not None else "whole-block-fallback"
            )
            if formula_bbox is not None:
                candidate["formula_subregion_bbox_model"] = formula_bbox
                candidate["formula_subregion_audit"] = formula_bbox_audit
                candidate["source_block_bbox_pdf"] = _document_block_bbox_to_pdf(
                    block,
                    page_width=page_width,
                    page_height=page_height,
                )
        candidates.append(candidate)
    for latex, issues in validation_issues_by_latex.items():
        if latex in matched_validation_latex:
            continue
        unresolved.append(
            {
                "block_id": None,
                "page": None,
                "role": "residual-formula",
                "reasons": sorted(issues),
                "reason": "validation-formula-not-mapped-to-document-block",
                "latex": latex,
            }
        )
    priority = {
        "residual-formula": 0,
        "residual-table-topology": 1,
        "residual-image-semantics": 2,
    }
    candidates.sort(
        key=lambda job: (
            priority.get(str(job.get("role") or ""), 9),
            int(job.get("page") or 0),
            str(job.get("block_id") or ""),
        )
    )
    selected = candidates[:max_jobs]
    deferred = candidates[max_jobs:]
    for job in deferred:
        job["deferred_reason"] = "document-residual-job-cap"
    roles = Counter(str(job["role"]) for job in selected)
    deferred_roles = Counter(str(job["role"]) for job in deferred)
    return {
        "schema_version": "falconest-document-residual-region-plan-1.0",
        "policy_version": "post-normalization-residual-regions-v1",
        "source_sha256": document.get("source", {}).get("sha256"),
        "page_count": document.get("source", {}).get("page_count"),
        "region_jobs": selected,
        "deferred_region_jobs": deferred,
        "unresolved": unresolved,
        "summary": {
            "candidate_jobs": len(candidates),
            "selected_jobs": len(selected),
            "deferred_jobs": len(deferred),
            "unresolved_jobs": len(unresolved),
            "roles": dict(sorted(roles.items())),
            "deferred_roles": dict(sorted(deferred_roles.items())),
            "equivalent_full_page_area": sum(float(job["area_ratio"]) for job in selected),
            "jobs_with_text_exclusions": sum(
                bool(job.get("excluded_text_regions")) for job in selected
            ),
            "excluded_text_blocks": sum(
                len(job.get("excluded_text_regions", [])) for job in selected
            ),
            "gold_used": False,
            "automatic_replacement_allowed": False,
        },
        "claim_boundary": (
            "Residual selection is based on output structure and missing fields, not Gold. "
            "Crops are review candidates and never authorize automatic semantic replacement."
        ),
    }


def render_region_crops(
    source: Path,
    plan: dict[str, Any],
    output_dir: Path,
    *,
    dpi: int = 300,
) -> dict[str, Any]:
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    output_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(source))
    rendered: list[dict[str, Any]] = []
    try:
        jobs_by_page: dict[int, list[dict[str, Any]]] = {}
        for job in plan.get("region_jobs", []):
            if isinstance(job, dict):
                jobs_by_page.setdefault(int(job.get("page") or 0), []).append(job)
        scale = dpi / 72.0
        for page_number, jobs in sorted(jobs_by_page.items()):
            if page_number < 1 or page_number > len(document):
                continue
            page = document.get_page(page_number - 1)
            try:
                page_width, page_height = page.get_size()
                image = page.render(scale=scale, may_draw_forms=True).to_pil().convert("RGB")
            finally:
                page.close()
            for job in jobs:
                bbox = _valid_bbox(job.get("bbox_pdf"), width=page_width, height=page_height)
                if bbox is None:
                    continue
                pixel_bbox = [
                    max(0, round(bbox[0] * scale)),
                    max(0, round((page_height - bbox[3]) * scale)),
                    min(image.width, round(bbox[2] * scale)),
                    min(image.height, round((page_height - bbox[1]) * scale)),
                ]
                if pixel_bbox[0] >= pixel_bbox[2] or pixel_bbox[1] >= pixel_bbox[3]:
                    continue
                safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(job["job_id"]))
                destination = output_dir / f"{safe_id}.png"
                crop = image.crop(tuple(pixel_bbox))
                source_asset = None
                source_sha256 = None
                mask_regions_pixels: list[list[int]] = []
                exclusions = job.get("excluded_text_regions")
                if isinstance(exclusions, list) and exclusions:
                    source_destination = output_dir / f"{safe_id}-source.png"
                    crop.save(source_destination, format="PNG", optimize=True)
                    source_asset = source_destination.name
                    source_sha256 = sha256_file(source_destination)
                    draw = ImageDraw.Draw(crop)
                    for exclusion in exclusions:
                        if not isinstance(exclusion, dict):
                            continue
                        exclusion_bbox = _valid_bbox(
                            exclusion.get("bbox_pdf"), width=page_width, height=page_height
                        )
                        if exclusion_bbox is None:
                            continue
                        page_pixels = [
                            max(0, round(exclusion_bbox[0] * scale)),
                            max(0, round((page_height - exclusion_bbox[3]) * scale)),
                            min(image.width, round(exclusion_bbox[2] * scale)),
                            min(image.height, round((page_height - exclusion_bbox[1]) * scale)),
                        ]
                        relative = [
                            max(0, page_pixels[0] - pixel_bbox[0]),
                            max(0, page_pixels[1] - pixel_bbox[1]),
                            min(crop.width, page_pixels[2] - pixel_bbox[0]),
                            min(crop.height, page_pixels[3] - pixel_bbox[1]),
                        ]
                        if relative[0] < relative[2] and relative[1] < relative[3]:
                            draw.rectangle(tuple(relative), fill=(255, 255, 255))
                            mask_regions_pixels.append(relative)
                crop.save(destination, format="PNG", optimize=True)
                rendered.append(
                    {
                        **job,
                        "asset": destination.name,
                        "sha256": sha256_file(destination),
                        "dpi": dpi,
                        "bbox_pixels": pixel_bbox,
                        "pixel_width": crop.width,
                        "pixel_height": crop.height,
                        "decontaminated": bool(mask_regions_pixels),
                        "mask_regions_pixels": mask_regions_pixels,
                        "source_asset": source_asset,
                        "source_sha256": source_sha256,
                    }
                )
    finally:
        document.close()
    return {
        "schema_version": "falconest-pdf-region-crops-1.0",
        "source_pdf": source.name,
        "source_sha256": sha256_file(source),
        "dpi": dpi,
        "rendered_regions": rendered,
        "rendered_count": len(rendered),
        "gold_used": False,
        "claim_boundary": (
            "Crops preserve source pixels and coordinates. When an image region contains a "
            "long text block already emitted by the main parser, the specialist asset masks "
            "that rectangle while retaining a hashed unmasked source crop. Rendered assets "
            "alone do not establish recognition or fusion accuracy."
        ),
    }
