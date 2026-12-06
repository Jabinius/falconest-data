from __future__ import annotations

from pathlib import Path

from pypdf import PdfWriter

from pipeline.validation.semantic_probes import _block_text, probe_pdf_semantic_risks


def _blank_pdf(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with path.open("wb") as handle:
        writer.write(handle)


def _document(text: str, *, facsimile_pages: int = 1) -> dict:
    return {
        "source": {"page_count": 1},
        "recognition": {"framework": "resilient-local-pdf"},
        "blocks": [
            {
                "page": 1,
                "type": "paragraph",
                "text": text,
            }
        ],
        "facsimile": {
            "pages": [{"page": index + 1} for index in range(facsimile_pages)]
        },
        "pdf_object_layer": {
            "xfa_present": False,
            "structure_tree_present": False,
            "acroform": {"fields": []},
            "annotations": [],
        },
    }


def test_semantic_probe_counts_structured_table_cells_as_output_text() -> None:
    block = {
        "type": "table",
        "table": {"cells": [["Row ID", "设备名称"], ["R001", "精密设备"]]},
    }
    assert _block_text(block) == "Row ID\n设备名称\nR001\n精密设备"


def test_semantic_probe_passes_without_unresolved_risks(tmp_path: Path) -> None:
    source = tmp_path / "blank.pdf"
    _blank_pdf(source)
    result = probe_pdf_semantic_risks(source, _document("editable text"))
    assert result["status"] == "PASS"
    assert result["critical_count"] == 0
    assert result["warning_count"] == 0
    assert result["gold_used"] is False
    assert result["content_replaced"] is False


def test_semantic_probe_requires_review_for_missing_structured_facts(
    tmp_path: Path,
) -> None:
    source = tmp_path / "blank.pdf"
    _blank_pdf(source)
    document = _document("unrelated output", facsimile_pages=0)
    document["pdf_object_layer"]["acroform"]["fields"] = [
        {"name": "customer", "value": "Ada Lovelace"}
    ]
    document["pdf_object_layer"]["annotations"] = [
        {"page": 1, "items": [{"contents": "Important reviewer note"}]}
    ]
    result = probe_pdf_semantic_risks(source, document)
    codes = {item["code"] for item in result["critical"]}
    assert result["status"] == "NEEDS_REVIEW"
    assert codes == {
        "annotation_content_missing",
        "facsimile_page_coverage_incomplete",
        "populated_form_value_missing",
    }


def test_semantic_probe_warns_for_preserved_but_unproved_pdf_semantics(
    tmp_path: Path,
) -> None:
    source = tmp_path / "blank.pdf"
    _blank_pdf(source)
    document = _document("editable text")
    document["pdf_object_layer"]["xfa_present"] = True
    document["pdf_object_layer"]["structure_tree_present"] = True
    result = probe_pdf_semantic_risks(source, document)
    codes = {item["code"] for item in result["warnings"]}
    assert result["critical_count"] == 0
    assert result["status"] == "NEEDS_REVIEW"
    assert codes == {"structure_tree_semantics_unverified", "xfa_behavior_unverified"}


def test_semantic_probe_keeps_native_coverage_supplement_in_review(
    tmp_path: Path,
) -> None:
    source = tmp_path / "blank.pdf"
    _blank_pdf(source)
    document = _document("primary text")
    document["blocks"].append(
        {
            "page": 1,
            "type": "paragraph",
            "text": "supplemented native text",
            "semantic_role": "native_text_coverage_supplement",
        }
    )
    result = probe_pdf_semantic_risks(source, document)
    assert result["critical_count"] == 0
    assert result["warning_count"] == 1
    assert result["warnings"][0]["code"] == (
        "native_text_coverage_supplement_requires_review"
    )
