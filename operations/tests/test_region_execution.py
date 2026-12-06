from __future__ import annotations

from pathlib import Path

from pypdf import PdfWriter

from pipeline.routing.region_execution import (
    build_document_residual_plan,
    build_region_execution_plan,
    render_region_crops,
)


def _profile(*pages: dict) -> dict:
    return {
        "source_pdf": "sample.pdf",
        "source_sha256": "abc",
        "page_count": len(pages),
        "pages": list(pages),
    }


def test_formula_risk_stays_local_while_missing_text_uses_full_page() -> None:
    plan = build_region_execution_plan(
        _profile(
            {
                "page": 1,
                "width": 600,
                "height": 800,
                "risks": {"formula_structure": True},
                "candidate_regions": [
                    {"role": "formula-candidate", "bbox": [20, 40, 220, 90], "object_count": 4}
                ],
            },
            {
                "page": 2,
                "width": 600,
                "height": 800,
                "risks": {"scan_or_missing_text_layer": True},
                "candidate_regions": [],
            },
        )
    )
    assert [job["page"] for job in plan["full_page_ocr_jobs"]] == [2]
    assert len(plan["region_jobs"]) == 1
    assert plan["region_jobs"][0]["specialist"] == "formula-recognition"
    assert plan["summary"]["gold_used"] is False


def test_region_job_cap_is_explicit_and_deferred() -> None:
    regions = [
        {"role": "formula-candidate", "bbox": [10 + index * 20, 40, 25 + index * 20, 60]}
        for index in range(5)
    ]
    plan = build_region_execution_plan(
        _profile(
            {
                "page": 1,
                "width": 600,
                "height": 800,
                "risks": {"formula_structure": True},
                "candidate_regions": regions,
            }
        ),
        max_region_jobs_per_page=2,
    )
    assert len(plan["region_jobs"]) == 2
    assert len(plan["deferred_region_jobs"]) == 3
    assert all(
        job["deferred_reason"] == "per-page-region-job-cap"
        for job in plan["deferred_region_jobs"]
    )


def test_rendered_crop_preserves_pdf_and_pixel_coordinates(tmp_path: Path) -> None:
    source = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    with source.open("wb") as stream:
        writer.write(stream)
    plan = {
        "region_jobs": [
            {
                "job_id": "p0001-formula-candidate-01",
                "page": 1,
                "role": "formula-candidate",
                "specialist": "formula-recognition",
                "bbox_pdf": [100, 200, 300, 300],
                "excluded_text_regions": [
                    {"block_id": "paragraph", "bbox_pdf": [200, 220, 280, 280]}
                ],
                "area_ratio": 1 / 24,
                "gold_used": False,
            }
        ]
    }
    manifest = render_region_crops(source, plan, tmp_path / "crops", dpi=144)
    item = manifest["rendered_regions"][0]
    assert manifest["rendered_count"] == 1
    assert item["bbox_pixels"] == [200, 1000, 600, 1200]
    assert item["pixel_width"] == 400
    assert item["pixel_height"] == 200
    assert len(item["sha256"]) == 64
    assert item["decontaminated"] is True
    assert item["mask_regions_pixels"] == [[200, 40, 360, 160]]
    assert item["source_asset"].endswith("-source.png")
    assert len(item["source_sha256"]) == 64


def test_document_residual_plan_selects_only_defects_and_maps_model_bbox() -> None:
    risk_profile = {
        "pages": [{"page": 1, "width": 600, "height": 800}],
    }
    document = {
        "source": {"sha256": "abc", "page_count": 1},
        "blocks": [
            {
                "id": "bad-formula",
                "type": "formula",
                "page": 1,
                "bbox": [100, 200, 500, 300],
                "latex": r"\frac{a}{b",
                "provenance": {"source_page_width": 1000, "source_page_height": 1000},
            },
            {
                "id": "good-formula",
                "type": "formula",
                "page": 1,
                "bbox": [100, 400, 500, 500],
                "latex": r"\frac{a}{b}",
                "provenance": {"source_page_width": 1000, "source_page_height": 1000},
            },
            {
                "id": "image",
                "type": "image",
                "page": 1,
                "bbox": [100, 600, 300, 800],
                "image": {"alt": "Image on page 1"},
                "provenance": {"source_page_width": 1000, "source_page_height": 1000},
            },
            {
                "id": "leaked-paragraph",
                "type": "paragraph",
                "page": 1,
                "bbox": [180, 620, 290, 700],
                "text": "Explain why this matrix is not invertible.",
                "provenance": {"source_page_width": 1000, "source_page_height": 1000},
            },
        ],
    }
    plan = build_document_residual_plan(document, risk_profile)
    assert plan["summary"]["selected_jobs"] == 2
    assert plan["summary"]["roles"] == {
        "residual-formula": 1,
        "residual-image-semantics": 1,
    }
    formula = next(job for job in plan["region_jobs"] if job["role"] == "residual-formula")
    assert formula["bbox_pdf"] == [54.0, 554.0, 306.0, 646.0]
    assert formula["automatic_replacement_allowed"] is False
    image = next(job for job in plan["region_jobs"] if job["role"] == "residual-image-semantics")
    assert image["excluded_text_regions"][0]["block_id"] == "leaked-paragraph"
    assert image["specialist_input_policy"] == "mask-already-extracted-long-text"
    assert plan["summary"]["jobs_with_text_exclusions"] == 1
    assert plan["summary"]["excluded_text_blocks"] == 1


def test_document_residual_cap_prioritizes_formula_before_image() -> None:
    risk_profile = {"pages": [{"page": 1, "width": 600, "height": 800}]}
    provenance = {"source_page_width": 1000, "source_page_height": 1000}
    document = {
        "source": {"sha256": "abc", "page_count": 1},
        "blocks": [
            {
                "id": "image-first",
                "type": "image",
                "page": 1,
                "bbox": [100, 100, 300, 300],
                "image": {"alt": "Image on page 1"},
                "provenance": provenance,
            },
            {
                "id": "formula-second",
                "type": "formula",
                "page": 1,
                "bbox": [100, 400, 300, 500],
                "latex": r"\frac{a}{b",
                "provenance": provenance,
            },
        ],
    }
    plan = build_document_residual_plan(document, risk_profile, max_jobs=1)
    assert plan["region_jobs"][0]["block_id"] == "formula-second"
    assert plan["summary"]["roles"] == {"residual-formula": 1}
    assert plan["summary"]["deferred_roles"] == {"residual-image-semantics": 1}


def test_document_residual_routes_inline_and_katex_formula_failures() -> None:
    risk_profile = {"pages": [{"page": 1, "width": 600, "height": 800}]}
    provenance = {"source_page_width": 1000, "source_page_height": 1000}
    document = {
        "source": {"sha256": "abc", "page_count": 1},
        "blocks": [
            {
                "id": "paragraph-with-bad-inline",
                "type": "paragraph",
                "page": 1,
                "bbox": [100, 100, 500, 200],
                "text": r"An inline formula $(\mathcal{L},[\cdot_{\lambda}]],\alpha)$ follows.",
                "inline_formulas": [r"(\mathcal{L},[\cdot_{\lambda}]],\alpha)"],
                "provenance": provenance,
            },
            {
                "id": "katex-only-display",
                "type": "formula",
                "page": 1,
                "bbox": [100, 300, 500, 400],
                "latex": r"x_i / x_xi",
                "provenance": provenance,
            },
            {
                "id": "table-with-katex-failure",
                "type": "table",
                "page": 1,
                "bbox": [100, 500, 500, 700],
                "table": {
                    "cells": [[r"$ c_i = \xi_i / \xi_x_i $", "value"]]
                },
                "provenance": provenance,
            },
        ],
    }
    formula_validation = {
        "formulas": [
            {
                "id": "f1",
                "latex": r"(\mathcal{L},[\cdot_{\lambda}]],\alpha)",
                "structural_errors": ["unbalanced_brackets"],
            },
            {"id": "f2", "latex": r"x_i / x_xi", "structural_errors": []},
            {
                "id": "f3",
                "latex": r"c_i = \xi_i / \xi_x_i",
                "structural_errors": [],
            },
        ],
        "katex": [
            {"id": "f1", "ok": True},
            {"id": "f2", "ok": False, "error": "Double subscript"},
            {"id": "f3", "ok": False, "error": "Double subscript"},
        ],
    }

    plan = build_document_residual_plan(
        document, risk_profile, formula_validation=formula_validation
    )

    assert plan["summary"]["roles"] == {"residual-formula": 3}
    assert plan["summary"]["unresolved_jobs"] == 0
    inline = next(
        job for job in plan["region_jobs"] if job["block_id"] == "paragraph-with-bad-inline"
    )
    assert inline["reasons"] == ["inline-formula[0]:unbalanced_brackets"]
    assert inline["formula_candidates"][0]["kind"] == "inline"
    assert inline["formula_crop_strategy"] == "subregion"
    assert inline["area_ratio"] < 0.05
    display = next(
        job for job in plan["region_jobs"] if job["block_id"] == "katex-only-display"
    )
    assert display["reasons"] == ["katex-render-failure"]
    table = next(
        job for job in plan["region_jobs"] if job["block_id"] == "table-with-katex-failure"
    )
    assert table["formula_candidates"][0]["kind"] == "table-cell"
    assert table["formula_candidates"][0]["column"] == 0
    assert table["formula_crop_strategy"] == "subregion"
    assert table["formula_subregion_audit"][0]["strategy"] == "table-grid-cell-v1"


def test_document_residual_prioritizes_deterministic_blank_repair_before_vision() -> None:
    provenance = {"source_page_width": 1000, "source_page_height": 1000}
    document = {
        "source": {"sha256": "abc", "page_count": 1},
        "blocks": [
            {
                "id": "blank",
                "type": "paragraph",
                "page": 1,
                "bbox": [100, 100, 500, 200],
                "text": r"Fill $\underline{\text{_____}}$ now.",
                "inline_formulas": [r"\underline{\text{_____}}"],
                "provenance": provenance,
            }
        ],
    }
    validation = {
        "formulas": [
            {
                "id": "f1",
                "latex": r"\underline{\text{_____}}",
                "structural_errors": [],
            }
        ],
        "katex": [{"id": "f1", "ok": False}],
    }

    plan = build_document_residual_plan(
        document,
        {"pages": [{"page": 1, "width": 600, "height": 800}]},
        formula_validation=validation,
    )

    job = plan["region_jobs"][0]
    assert job["specialist_order"] == [
        "deterministic-formula-syntax-repair",
        "formula-recognition",
    ]
    assert job["deterministic_formula_candidates"][0]["candidate_latex"] == (
        r"\underline{\text{\_\_\_\_\_}}"
    )
