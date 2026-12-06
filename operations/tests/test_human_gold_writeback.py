from __future__ import annotations

import copy

import pytest

from pipeline.export.unified import render_document_outputs
from pipeline.fusion.human_gold import (
    HumanGoldWritebackError,
    apply_human_gold_writeback,
)
from pipeline.protocol import validate_document


SOURCE_SHA = "a" * 64
DOCUMENT_SHA = "b" * 64
REGION_SHA = "c" * 64
FORMULA_SHA = "d" * 64


def _block(block_id: str, block_type: str, page: int, order: int) -> dict:
    value = {
        "id": block_id,
        "type": block_type,
        "page": page,
        "reading_order": order,
        "confidence": None,
        "confidence_source": "unavailable",
        "bbox": [0.0, float(order * 10), 100.0, float(order * 10 + 8)],
        "provenance": {
            "framework": "fixture",
            "framework_version": "1.0",
            "mode": "test",
            "page": page,
        },
    }
    if block_type == "formula":
        value["latex"] = "x=0"
    elif block_type == "table":
        value["table"] = {"cells": [["old"]], "markdown": "| old |", "tsv": "old"}
    elif block_type == "image":
        value["image"] = {"asset_ref": "raw/assets/figure.png", "alt": ""}
    else:
        value["text"] = block_id
        value["markdown"] = block_id
    return value


def _document() -> dict:
    value = {
        "schema_version": "3.0.1",
        "run_id": "human-gold-writeback-fixture",
        "source": {"file_name": "fixture.pdf", "sha256": SOURCE_SHA, "page_count": 2},
        "recognition": {
            "framework": "fixture",
            "version": "1.0",
            "mode": "test",
            "offline": True,
        },
        "blocks": [
            _block("p1", "paragraph", 1, 0),
            _block("p2", "paragraph", 1, 1),
            _block("f1", "formula", 2, 2),
            _block("t1", "table", 2, 3),
            _block("i1", "image", 2, 4),
        ],
    }
    validate_document(value)
    return value


def _region_gold() -> dict:
    return {
        "schema_version": "falconest-region-human-gold-1.0",
        "status": "VERIFIED",
        "human_verified": True,
        "score_eligible": True,
        "holdout": False,
        "counts": {"expected": 3, "verified": 3, "unresolved": 0},
        "items": [
            {
                "id": "order-1",
                "axis": "reading_order",
                "gold": ["ann-b", "ann-a"],
                "basis": "two-distinct-reviewers-canonical-agreement",
            },
            {
                "id": "table-1",
                "axis": "table",
                "gold": (
                    "<table><tr><th rowspan='2'>Name</th><th>Value</th></tr>"
                    "<tr><td>A &amp; B</td></tr></table>"
                ),
                "basis": "distinct-third-reviewer-adjudication",
            },
            {
                "id": "image-1",
                "axis": "image_semantics",
                "gold": {
                    "literal_description": "A red arrow points right",
                    "facts": ["the arrow is red", "the arrow points right"],
                    "visible_text": "RIGHT",
                },
                "basis": "distinct-third-reviewer-adjudication",
            },
        ],
    }


def _formula_gold() -> dict:
    return {
        "schema_version": "falconest-formula-human-gold-1.0",
        "status": "VERIFIED",
        "human_verified": True,
        "score_eligible": True,
        "counts": {"expected": 1, "verified": 1, "unresolved": 0},
        "items": [
            {
                "job_id": "formula-1",
                "block_id": "f1",
                "page": 2,
                "gold_latex": r"x=\frac{1}{2}",
                "basis": "third-reviewer-adjudication",
            }
        ],
    }


def _plan() -> dict:
    return {
        "schema_version": "falconest-human-gold-writeback-plan-1.0",
        "source_sha256": SOURCE_SHA,
        "document_sha256": DOCUMENT_SHA,
        "authorities": {
            "structure": {
                "sha256": REGION_SHA,
                "schema_version": "falconest-region-human-gold-1.0",
            },
            "formula": {
                "sha256": FORMULA_SHA,
                "schema_version": "falconest-formula-human-gold-1.0",
            },
        },
        "items": [
            {
                "authority_id": "structure",
                "gold_item_id": "order-1",
                "axis": "reading_order",
                "page": 1,
                "annotation_to_block_id": {"ann-a": "p1", "ann-b": "p2"},
            },
            {
                "authority_id": "structure",
                "gold_item_id": "table-1",
                "axis": "table",
                "target_block_id": "t1",
            },
            {
                "authority_id": "structure",
                "gold_item_id": "image-1",
                "axis": "image_semantics",
                "target_block_id": "i1",
            },
            {
                "authority_id": "formula",
                "gold_item_id": "formula-1",
                "axis": "formula",
                "target_block_id": "f1",
            },
        ],
    }


def _authorities() -> dict:
    return {
        "structure": {"sha256": REGION_SHA, "document": _region_gold()},
        "formula": {"sha256": FORMULA_SHA, "document": _formula_gold()},
    }


def test_complete_hash_bound_human_gold_writes_all_four_axes(tmp_path) -> None:
    source = _document()
    result = apply_human_gold_writeback(
        source,
        document_sha256=DOCUMENT_SHA,
        plan=_plan(),
        authorities=_authorities(),
    )
    validate_document(result)
    assert [item["id"] for item in result["blocks"]] == ["p2", "p1", "f1", "t1", "i1"]
    assert [item["reading_order"] for item in result["blocks"]] == list(range(5))
    by_id = {item["id"]: item for item in result["blocks"]}
    assert by_id["f1"]["latex"] == r"x=\frac{1}{2}"
    assert by_id["f1"]["latex_source"] == "x=0"
    assert by_id["f1"]["natural_language"]["requires_review"] is True
    assert by_id["t1"]["table"]["cells"] == [["Name", "Value"], ["", "A & B"]]
    assert by_id["t1"]["table"]["spans"] == [
        {"row": 0, "column": 0, "row_span": 2, "column_span": 1, "text": "Name"}
    ]
    assert by_id["i1"]["description"] == "A red arrow points right"
    assert by_id["i1"]["natural_language"]["complete"] is True
    assert by_id["i1"]["natural_language"]["requires_review"] is False
    visible = by_id["i1"]["field_candidates"]["image.visible_text"][-1]
    assert visible["selected"] is True
    assert visible["value"] == "RIGHT"
    assert result["human_gold_writeback"]["axis_counts"] == {
        "reading_order": 1,
        "table": 1,
        "image_semantics": 1,
        "formula": 1,
    }
    assert result["human_gold_writeback"]["holdout"] is False
    assert result["human_gold_writeback"]["universal_accuracy_proof"] is False
    assert source == _document(), "writeback must not mutate the input document"
    output = tmp_path / "output"
    raw = output / "raw"
    output.mkdir()
    raw.mkdir()
    render_document_outputs(result, output, raw)
    html_value = (output / "document.html").read_text(encoding="utf-8")
    markdown_value = (output / "document.md").read_text(encoding="utf-8")
    text_value = (output / "document.txt").read_text(encoding="utf-8")
    assert "A red arrow points right" in html_value
    assert "图片内可见文字" in html_value and "RIGHT" in html_value
    assert "rowspan=\"2\"" in html_value
    assert "A &amp; B" in html_value
    assert r"x=\frac{1}{2}" in markdown_value
    assert "Name" in markdown_value and "A & B" in markdown_value
    assert "A red arrow points right" in text_value
    assert "\ufffd" not in html_value + markdown_value + text_value


@pytest.mark.parametrize("failure", ["document_hash", "gold_hash", "partial_gold"])
def test_writeback_rejects_unbound_or_incomplete_authority(failure: str) -> None:
    plan = _plan()
    authorities = _authorities()
    document_sha = DOCUMENT_SHA
    if failure == "document_hash":
        document_sha = "0" * 64
    elif failure == "gold_hash":
        authorities["structure"]["sha256"] = "0" * 64
    else:
        authorities["structure"]["document"]["status"] = "PARTIAL_UNRESOLVED"
        authorities["structure"]["document"]["human_verified"] = False
        authorities["structure"]["document"]["counts"]["unresolved"] = 1
    with pytest.raises(HumanGoldWritebackError):
        apply_human_gold_writeback(
            _document(),
            document_sha256=document_sha,
            plan=plan,
            authorities=authorities,
        )


def test_cross_model_consensus_cannot_masquerade_as_human_gold() -> None:
    authorities = _authorities()
    authorities["structure"]["document"] = {
        "schema_version": "falconest-region-human-gold-1.0",
        "status": "CANDIDATES_COMPARED_NO_AUTOMATIC_SELECTION",
        "human_verified": False,
        "score_eligible": False,
        "counts": {"expected": 3, "verified": 0, "unresolved": 3},
        "items": _region_gold()["items"],
    }
    with pytest.raises(HumanGoldWritebackError, match="not complete verified Gold"):
        apply_human_gold_writeback(
            _document(),
            document_sha256=DOCUMENT_SHA,
            plan=_plan(),
            authorities=authorities,
        )


def test_duplicate_target_is_rejected_without_mutating_input() -> None:
    source = _document()
    original = copy.deepcopy(source)
    plan = _plan()
    plan["items"].append(
        {
            "authority_id": "formula",
            "gold_item_id": "formula-1",
            "axis": "formula",
            "target_block_id": "f1",
        }
    )
    with pytest.raises(HumanGoldWritebackError):
        apply_human_gold_writeback(
            source,
            document_sha256=DOCUMENT_SHA,
            plan=plan,
            authorities=_authorities(),
        )
    assert source == original
