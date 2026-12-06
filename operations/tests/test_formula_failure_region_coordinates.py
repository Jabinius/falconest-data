from __future__ import annotations

import json

import pytest

from scripts.audit_formula_failure_regions import (
    _docling_pdf_bbox,
    _raw_page_result_path,
    _raw_page_shape,
)


def test_docling_bottomleft_bbox_maps_to_pdfplumber_topleft() -> None:
    mapped = _docling_pdf_bbox(
        [100.0, 200.0, 300.0, 260.0],
        pdf_width=612.0,
        pdf_height=792.0,
        padding=10.0,
    )
    assert mapped == (90.0, 522.0, 310.0, 602.0)


def test_docling_bottomleft_bbox_clamps_to_page() -> None:
    mapped = _docling_pdf_bbox(
        [2.0, 3.0, 610.0, 790.0],
        pdf_width=612.0,
        pdf_height=792.0,
        padding=16.0,
    )
    assert mapped == (0.0, 0.0, 612.0, 792.0)


def test_raw_page_shape_supports_composite_specialist_layout(tmp_path) -> None:
    page = tmp_path / "raw" / "paddle-scan-specialist" / "source_7_res.json"
    page.parent.mkdir(parents=True)
    page.write_text(json.dumps({"width": 1400, "height": 2000}), encoding="utf-8")

    assert _raw_page_result_path(tmp_path, 8) == page
    assert _raw_page_shape(tmp_path, 8) == (1400.0, 2000.0)


def test_raw_page_result_path_rejects_ambiguous_unknown_layouts(tmp_path) -> None:
    for name in ("candidate-a", "candidate-b"):
        page = tmp_path / "raw" / name / "source_0_res.json"
        page.parent.mkdir(parents=True)
        page.write_text(json.dumps({"width": 1, "height": 1}), encoding="utf-8")

    with pytest.raises(RuntimeError, match="Ambiguous Paddle raw page evidence"):
        _raw_page_result_path(tmp_path, 1)
