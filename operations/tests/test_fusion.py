from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

from pipeline.export.unified import document_markdown, render_document_outputs
from pipeline.fusion import attach_image_candidate_bundle, fuse_documents
from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document, validate_html
from pipeline.routing.confidence import classify_block_route


SOURCE = {
    "file_name": "sample.pdf",
    "sha256": "a" * 64,
    "size_bytes": 100,
    "page_count": 1,
}


def _block(
    block_id: str,
    block_type: str,
    value: Any,
    reading_order: int,
    *,
    framework: str,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "id": block_id,
        "type": block_type,
        "page": 1,
        "reading_order": reading_order,
        "confidence": None,
        "confidence_source": "unavailable",
        "bbox": [0.0, float(reading_order * 100), 1000.0, float(reading_order * 100 + 80)],
        "provenance": {
            "framework": framework,
            "framework_version": "1.0",
            "mode": "test",
            "page": 1,
            "bbox_coordinate_space": "normalized-1000",
        },
    }
    if block_type == "formula":
        block["latex"] = str(value)
        block["markdown"] = f"\\[\n{value}\n\\]"
    elif block_type == "table":
        cells = value
        block["table"] = {
            "cells": cells,
            "markdown": "\n".join(
                "| " + " | ".join(row) + " |" for row in cells
            ),
            "tsv": "\n".join("\t".join(row) for row in cells),
            "spans": [],
        }
    elif block_type == "image":
        block["image"] = {
            "asset_ref": f"asset-{block_id}",
            "alt": str(value),
            "caption": str(value),
        }
    else:
        block["text"] = str(value)
        block["markdown"] = str(value)
    return block


def _document(
    framework: str,
    blocks: list[dict[str, Any]],
    *,
    source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "3.0.1",
        "run_id": framework,
        "created_at": "2026-07-30T00:00:00Z",
        "source": dict(source or SOURCE),
        "recognition": {
            "framework": framework,
            "version": "1.0",
            "mode": "test",
            "elapsed_seconds": 1.5,
            "offline": True,
        },
        "blocks": blocks,
    }


def test_selected_source_grounded_image_text_exports_without_changing_image_schema(
    tmp_path: Path,
) -> None:
    image = _block("image-1", "image", "Original caption", 0, framework="primary")
    image["field_candidates"] = {
        "image.visible_text": [
            {"value": "x = 4", "selected": True, "selection_reason": "source-grounded"}
        ]
    }
    document = _document("primary", [image])

    validate_document(document)
    render_document_outputs(document, tmp_path, tmp_path)

    markdown_value = (tmp_path / "document.md").read_text(encoding="utf-8")
    text_value = (tmp_path / "document.txt").read_text(encoding="utf-8")
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    assert "**图片内可见文字：** x = 4" in markdown_value
    assert "Original caption\n\nx = 4" in text_value
    assert 'data-field="image.visible_text"' in html_value
    assert "图片内可见文字：</strong> x = 4" in html_value
    assert 'data-copy-text="Original caption\n\nx = 4"' in html_value
    assert "visible_text" not in image["image"]


def test_image_candidate_bundle_is_attached_as_review_only_and_rendered_outside_copy(
    tmp_path: Path,
) -> None:
    image = _block("image-1", "image", "", 0, framework="primary")
    image["image"]["alt"] = "Image on page 1"
    document = _document("primary", [image])
    bundle = {
        "status": "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION",
        "score_eligible": False,
        "promoted": False,
        "items": [
            {
                "id": "image-1",
                "candidates": [
                    {
                        "provider": "florence-2",
                        "outputs": [
                            {
                                "role": "caption",
                                "text_or_structure": {"caption": "A triangle diagram."},
                            },
                            {
                                "role": "visible_text",
                                "text_or_structure": {"ocr": "x_1 x_2"},
                            },
                        ],
                    }
                ],
            }
        ],
    }

    attach_image_candidate_bundle(document, bundle)
    image = document["blocks"][0]
    assert image["image"]["alt"] == "Image on page 1"
    assert image["requires_review"] is True
    assert image["field_candidates"]["image.alt"][0]["selected"] is False
    assert document["transcription"]["image_candidate_bundle"]["semantic_replacements"] == 0

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    assert "Review-only image candidates (not selected)" in html_value
    assert "A triangle diagram." in html_value
    assert "x_1 x_2" in html_value
    # Review evidence must not leak into segmented-copy text.
    assert 'data-copy-text="Image on page 1"' in html_value
    assert 'data-copy-text="Image on page 1 A triangle diagram.' not in html_value


def test_generic_image_placeholder_keeps_specialist_route_open() -> None:
    image = _block("image-1", "image", "Image on page 1", 0, framework="primary")
    route = classify_block_route(image)
    assert route["stage"] == "image-specialist-or-review"
    assert route["requires_review"] is True


def test_infinity_normalization_preserves_structure_and_suppressed_evidence(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.txt"
    source.write_text("source", encoding="utf-8")
    structured = tmp_path / "infinity.json"
    structured.write_text(
        json.dumps(
            [
                {
                    "category": "header",
                    "text": "Repeated header",
                    "bbox": [0, 0, 1000, 40],
                },
                {
                    "category": "title",
                    "text": "# Results",
                    "bbox": [0, 50, 1000, 100],
                },
                {
                    "category": "formula",
                    "text": "$x^2+y^2$",
                    "bbox": [100, 120, 900, 220],
                },
                {
                    "category": "table",
                    "text": (
                        "<table><tr><th colspan='2'>Model</th></tr>"
                        "<tr><td rowspan='2'>A</td><td>1</td></tr>"
                        "<tr><td>2</td></tr></table>"
                    ),
                    "bbox": [50, 250, 950, 600],
                },
                {
                    "category": "figure",
                    "text": "",
                    "bbox": [50, 620, 950, 900],
                },
                {
                    "category": "figure_caption",
                    "text": "Figure 1. Overview",
                    "bbox": [50, 910, 950, 950],
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    document = normalize_document(
        source=source,
        framework="infinity-parser2-flash",
        version="cfddc4106b0a",
        mode="doc2json-fp16-p8388608",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=2.0,
        run_id="infinity",
        raw_root=tmp_path,
    )

    validate_document(document)
    assert [block["type"] for block in document["blocks"]] == [
        "paragraph",
        "heading",
        "formula",
        "table",
        "image",
        "paragraph",
    ]
    assert document["blocks"][0]["suppressed"] is True
    assert document["blocks"][1]["text"] == "Results"
    assert document["blocks"][2]["latex"] == "x^2+y^2"
    table = document["blocks"][3]["table"]
    assert table["cells"] == [
        ["Model", ""],
        ["A", "1"],
        ["", "2"],
    ]
    assert table["spans"][0]["column_span"] == 2
    assert table["spans"][0]["header"] is True
    assert table["spans"][1]["row_span"] == 2
    assert document["blocks"][4]["image"]["caption"] == "Figure 1. Overview"
    assert document["blocks"][5]["suppressed"] is True
    assert document["blocks"][5]["provenance"]["linked_to"] == "p1-b5"

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    validate_html(document, html_value)
    assert html_value.count('class="block-copy"') == len(document["blocks"])
    assert "查看未采用或已合并的识别证据" in html_value
    assert 'colspan="2"' in html_value
    assert 'rowspan="2"' in html_value
    assert "\ufffd" not in html_value
    markdown_value = (tmp_path / "document.md").read_text(encoding="utf-8")
    assert "Repeated header" not in markdown_value
    assert markdown_value.count("Figure 1. Overview") == 2
    # Pipe-table Markdown cannot encode these spans; the rich-text Markdown
    # export must retain an inline HTML table instead of flattening the grid.
    assert markdown_value.count("<table") == 1
    assert 'colspan="2"' in markdown_value
    assert 'rowspan="2"' in markdown_value


def test_fusion_retains_primary_conflicts_and_unmatched_candidates() -> None:
    primary = _document(
        "primary",
        [
            _block("p1", "formula", "x^2", 0, framework="primary"),
            _block("p2", "paragraph", "Conclusion", 1, framework="primary"),
        ],
    )
    auxiliary = _document(
        "auxiliary",
        [
            _block("a1", "formula", "x^3", 0, framework="auxiliary"),
            _block("a2", "paragraph", "Conclusion", 1, framework="auxiliary"),
            _block(
                "a3",
                "table",
                [["Metric", "Value"], ["A", "1"]],
                2,
                framework="auxiliary",
            ),
        ],
    )

    fused = fuse_documents(primary, [auxiliary], run_id="fused")

    validate_document(fused)
    assert fused["fusion"]["no_gold_decisions"] is True
    assert fused["fusion"]["conflict_count"] == 1
    assert fused["fusion"]["consensus_count"] == 1
    assert fused["fusion"]["candidate_only_count"] == 1
    assert fused["fusion"]["requires_review"] is True
    assert fused["blocks"][0]["latex"] == "x^2"
    assert fused["blocks"][0]["requires_review"] is True
    assert fused["blocks"][0]["candidate_alternatives"][0]["value"] == "x^3"
    assert fused["blocks"][0]["candidate_alternatives"][0]["selected"] is False
    candidate_only = next(
        block for block in fused["blocks"] if block.get("candidate_only")
    )
    assert candidate_only["type"] == "table"
    assert candidate_only["suppressed"] is True
    assert candidate_only["requires_review"] is True
    assert [block["reading_order"] for block in fused["blocks"]] == [0, 1, 2]


def test_fusion_derives_confidence_only_from_consensus() -> None:
    primary = _document(
        "primary",
        [_block("p1", "formula", r"\frac{a}{b}", 0, framework="primary")],
    )
    auxiliary = _document(
        "auxiliary",
        [_block("a1", "formula", r"\frac{a}{b}", 0, framework="auxiliary")],
    )
    primary["rendering"] = {
        "preserve_primary_markdown": True,
        "primary_markdown": "$$\\frac{a}{b}$$\n",
    }

    fused = fuse_documents(primary, [auxiliary])

    validate_document(fused)
    block = fused["blocks"][0]
    assert block["confidence"] == 0.95
    assert block["confidence_source"] == "derived"
    assert block["candidate_alternatives"][0]["agreement"] == "exact"
    assert fused["fusion"]["requires_review"] is False
    assert fused["rendering"]["preserved_by_fusion"] is True
    assert document_markdown(fused, Path(".")) == "$$\\frac{a}{b}$$\n"


def test_consensus_safe_selects_only_two_distinct_auxiliary_agreements() -> None:
    primary = _document(
        "primary",
        [_block("p1", "paragraph", "The cats", 0, framework="primary")],
    )
    auxiliary_a = _document(
        "auxiliary-a",
        [_block("a1", "paragraph", "The cat", 0, framework="auxiliary-a")],
    )
    auxiliary_b = _document(
        "auxiliary-b",
        [_block("b1", "paragraph", "The cat", 0, framework="auxiliary-b")],
    )

    fused = fuse_documents(
        primary,
        [auxiliary_a, auxiliary_b],
        selection_mode="consensus-safe",
    )

    validate_document(fused)
    block = fused["blocks"][0]
    assert block["text"] == "The cat"
    assert fused["fusion"]["selection_mode"] == "consensus-safe"
    assert fused["fusion"]["safe_consensus_count"] == 1
    assert fused["routing"]["status"] == "ANNOTATED_WITH_UNSCORED_CONSENSUS_SELECTIONS"
    assert block["routing"]["stage"] == "consensus-safe-selected"
    assert block["routing"]["requires_review"] is True
    assert block["routing"]["semantic_candidate_replacement_allowed"] is True
    assert block["fusion"]["selected_source_indices"] == ["1", "2"]
    assert sum(
        bool(candidate.get("selected"))
        for candidate in block["candidate_alternatives"]
    ) == 1


def test_consensus_safe_never_selects_image_semantics() -> None:
    primary = _document(
        "primary",
        [_block("p1", "image", "", 0, framework="primary")],
    )
    auxiliary_a = _document(
        "auxiliary-a",
        [_block("a1", "image", "A microscope", 0, framework="auxiliary-a")],
    )
    auxiliary_b = _document(
        "auxiliary-b",
        [_block("b1", "image", "A microscope", 0, framework="auxiliary-b")],
    )

    fused = fuse_documents(
        primary,
        [auxiliary_a, auxiliary_b],
        selection_mode="consensus-safe",
    )

    validate_document(fused)
    image = fused["blocks"][0]
    assert image["image"]["alt"] == ""
    assert fused["fusion"]["safe_consensus_count"] == 0
    assert image["routing"]["stage"] == "primary-preserved-conflict"
    assert image["candidate_alternatives"][0]["selected"] is False


def test_consensus_safe_rejects_candidate_that_drops_inline_math_markers() -> None:
    primary_text = "The result $x^2$ is stable and this paragraph has more context."
    auxiliary_text = "The result x 2 is stable and this paragraph has more context."
    primary = _document(
        "primary",
        [_block("p1", "paragraph", primary_text, 0, framework="primary")],
    )
    auxiliary_a = _document(
        "auxiliary-a",
        [_block("a1", "paragraph", auxiliary_text, 0, framework="auxiliary-a")],
    )
    auxiliary_b = _document(
        "auxiliary-b",
        [_block("b1", "paragraph", auxiliary_text, 0, framework="auxiliary-b")],
    )

    fused = fuse_documents(
        primary,
        [auxiliary_a, auxiliary_b],
        selection_mode="consensus-safe",
    )

    validate_document(fused)
    block = fused["blocks"][0]
    assert block["text"] == primary_text
    assert fused["fusion"]["safe_consensus_count"] == 0
    assert all(
        candidate.get("selection_rejected_reason")
        == "candidate-drops-or-changes-inline-math-markers"
        for candidate in block["candidate_alternatives"]
    )


def test_consensus_safe_rejects_table_shape_loss() -> None:
    primary = _document(
        "primary",
        [_block("p1", "table", [["A", "B"], ["1", "2"]], 0, framework="primary")],
    )
    auxiliary_cells = [["A"], ["1"]]
    auxiliary_a = _document(
        "auxiliary-a",
        [_block("a1", "table", auxiliary_cells, 0, framework="auxiliary-a")],
    )
    auxiliary_b = _document(
        "auxiliary-b",
        [_block("b1", "table", auxiliary_cells, 0, framework="auxiliary-b")],
    )

    fused = fuse_documents(
        primary,
        [auxiliary_a, auxiliary_b],
        selection_mode="consensus-safe",
    )

    validate_document(fused)
    assert fused["blocks"][0]["table"]["cells"] == [["A", "B"], ["1", "2"]]
    assert fused["fusion"]["safe_consensus_count"] == 0
    assert all(
        candidate.get("selection_rejected_reason") == "candidate-changes-table-shape"
        for candidate in fused["blocks"][0]["candidate_alternatives"]
    )


def test_consensus_safe_rejects_formula_structure_risk() -> None:
    primary = _document(
        "primary",
        [_block("p1", "formula", r"\frac{a}{b}", 0, framework="primary")],
    )
    auxiliary_formula = r"\frac{a}{b"
    auxiliary_a = _document(
        "auxiliary-a",
        [_block("a1", "formula", auxiliary_formula, 0, framework="auxiliary-a")],
    )
    auxiliary_b = _document(
        "auxiliary-b",
        [_block("b1", "formula", auxiliary_formula, 0, framework="auxiliary-b")],
    )

    fused = fuse_documents(
        primary,
        [auxiliary_a, auxiliary_b],
        selection_mode="consensus-safe",
    )

    validate_document(fused)
    assert fused["blocks"][0]["latex"] == r"\frac{a}{b}"
    assert fused["fusion"]["safe_consensus_count"] == 0
    assert all(
        candidate.get("selection_rejected_reason")
        == "candidate-formula-renderability-risk:unbalanced_braces"
        for candidate in fused["blocks"][0]["candidate_alternatives"]
    )


def test_fusion_rejects_unknown_selection_mode() -> None:
    primary = _document(
        "primary",
        [_block("p1", "paragraph", "A", 0, framework="primary")],
    )
    with pytest.raises(ValueError, match="Unsupported fusion selection mode"):
        fuse_documents(primary, [], selection_mode="unsafe")


def test_candidate_only_image_asset_is_namespaced_for_html(
    tmp_path: Path,
) -> None:
    primary_image = _block("p1", "image", "primary", 0, framework="primary")
    auxiliary_image = _block(
        "a1", "image", "auxiliary", 8, framework="auxiliary"
    )
    auxiliary_image["image"]["asset_ref"] = primary_image["image"]["asset_ref"]

    fused = fuse_documents(
        _document("primary", [primary_image]),
        [_document("auxiliary", [auxiliary_image])],
    )
    candidate = next(block for block in fused["blocks"] if block.get("candidate_only"))

    assert candidate["image"]["asset_ref"] == "candidate-1-asset-p1"
    render_document_outputs(fused, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    validate_html(fused, html_value)
    assert html_value.count('data-asset-ref="asset-p1"') == 1
    assert html_value.count('data-asset-ref="candidate-1-asset-p1"') == 1


def test_html_preserves_cross_page_table_link_metadata(tmp_path: Path) -> None:
    table = _block(
        "p1",
        "table",
        [["ID", "Status"], ["R001", "PASS"]],
        0,
        framework="primary",
    )
    table["cross_page_table"] = {
        "id": "cross-page-table-p0001-01",
        "part": 1,
        "parts": 2,
        "candidate_only": True,
        "requires_review": True,
    }
    document = _document("primary", [table])
    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    validate_html(document, html_value)
    assert 'data-cross-page-table="cross-page-table-p0001-01"' in html_value


def test_spatially_aligned_image_retains_alt_as_unselected_review_candidate() -> None:
    primary_image = _block("p1", "image", "", 0, framework="primary")
    auxiliary_image = _block(
        "a1",
        "image",
        "Portrait of a researcher beside a microscope.",
        0,
        framework="auxiliary",
    )

    fused = fuse_documents(
        _document("primary", [primary_image]),
        [_document("auxiliary", [auxiliary_image])],
    )
    image = fused["blocks"][0]

    assert fused["fusion"]["candidate_only_count"] == 0
    assert image["image"]["alt"] == ""
    assert image["requires_review"] is True
    candidate = image["field_candidates"]["image.alt"][0]
    assert candidate["value"] == "Portrait of a researcher beside a microscope."
    assert candidate["bbox_iou"] == 1.0
    assert candidate["selected"] is False
    assert image["candidate_alternatives"][0]["candidate_fields"] == ["image.alt"]
    assert image["routing"]["semantic_candidate_replacement_allowed"] is False


def test_html_wraps_leading_alignment_marker_without_changing_latex_source(
    tmp_path: Path,
) -> None:
    latex = r"& x &= y \\ & z &= 1"
    document = _document(
        "primary",
        [_block("p1", "formula", latex, 0, framework="primary")],
    )

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")

    assert 'data-render-transform="aligned-wrapper"' in html_value
    assert r"\begin{aligned}&amp; x &amp;= y" in html_value
    assert (
        '<annotation encoding="application/x-tex">'
        r"&amp; x &amp;= y \\ &amp; z &amp;= 1"
        "</annotation>"
    ) in html_value
    assert 'data-copy-text="\\[\n&amp; x &amp;= y' in html_value
    assert "invalidEmptyMathMLSpacing" in html_value
    assert 'String(name).toLowerCase() === "columnspacing"' in html_value


def test_html_repairs_outer_alignment_separator_for_rendering_only(
    tmp_path: Path,
) -> None:
    latex = (
        r"\begin{aligned} A & = B \end{aligned} "
        r"& \left(\text{or}\right)"
    )
    document = _document(
        "primary",
        [_block("p1", "formula", latex, 0, framework="primary")],
    )

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")

    assert (
        'data-render-transform="outer-alignment-separator-to-spacing"'
        in html_value
    )
    assert r"\end{aligned} \qquad \left(" in html_value
    assert (
        '<annotation encoding="application/x-tex">'
        r"\begin{aligned} A &amp; = B \end{aligned} "
        r"&amp; \left(\text{or}\right)"
        "</annotation>"
    ) in html_value


def test_html_uses_source_formula_crop_when_exact_transcription_is_unproved(
    tmp_path: Path,
) -> None:
    crop = tmp_path / "formula-fallback.png"
    crop.write_bytes(b"local-png-evidence")
    formula = _block(
        "p1",
        "formula",
        r"\begin{array}{c}broken",
        0,
        framework="primary",
    )
    formula["requires_review"] = True
    formula["formula_visual_fallback"] = {
        "source_asset": crop.name,
        "sha256": "b" * 64,
        "page": 1,
        "alt": "源 PDF 公式原貌图",
    }
    document = _document("primary", [formula])

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")

    assert 'class="formula-visual-fallback"' in html_value
    assert 'src="data:image/png;base64,' in html_value
    assert 'data-copy-confidence="review-only"' in html_value
    assert 'aria-label="复制 LaTeX 候选"' in html_value
    assert "自动转录未通过精确性门禁" in html_value
    assert r"\begin{array}{c}broken" in html_value
    assert "falconest-math-render" not in html_value


def test_image_visual_fallback_is_explicitly_rendered_in_html_and_docx(
    tmp_path: Path,
) -> None:
    crop = tmp_path / "image-crop.png"
    crop.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
            "1f15c4890000000d49444154789c6360f8cfc000000301010018dd8db4"
            "0000000049454e44ae426082"
        )
    )
    image = _block("p1", "image", "", 0, framework="primary")
    image["provenance"]["source_asset"] = "missing-original.png"
    image["image_visual_fallback"] = {
        "source_asset": crop.name,
        "sha256": "a" * 64,
        "source_page": 1,
        "selected": False,
        "requires_review": True,
    }
    document = _document("primary", [image])

    render_document_outputs(document, tmp_path, tmp_path)
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    assert 'class="image-visual-fallback"' in html_value
    assert 'data-visual-fallback="true"' in html_value
    with ZipFile(tmp_path / "document.docx") as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        assert "FALCONEST_IMAGE_VISUAL_FALLBACK" in xml
        assert "p1" in xml
        assert "word/media/image1.png" in archive.namelist()


def test_infinity_caption_before_table_attaches_to_next_table(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.txt"
    source.write_text("source", encoding="utf-8")
    structured = tmp_path / "infinity.json"
    structured.write_text(
        json.dumps(
            [
                {
                    "category": "table_caption",
                    "text": "Table 1. Results",
                    "bbox": [0, 0, 1000, 30],
                },
                {
                    "category": "table",
                    "text": (
                        "<table><tr><th>A</th><th>B</th></tr>"
                        "<tr><td>1</td><td>2</td></tr></table>"
                    ),
                    "bbox": [0, 40, 1000, 500],
                },
            ]
        ),
        encoding="utf-8",
    )

    document = normalize_document(
        source=source,
        framework="infinity-parser2-flash",
        version="1",
        mode="test",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="caption-before-table",
    )

    caption, table = document["blocks"]
    assert caption["suppressed"] is True
    assert caption["provenance"]["linked_to"] == table["id"]
    assert table["caption"] == "Table 1. Results"


def test_fusion_detects_reading_order_inversion() -> None:
    primary = _document(
        "primary",
        [
            _block("p1", "paragraph", "Alpha", 0, framework="primary"),
            _block("p2", "paragraph", "Beta", 1, framework="primary"),
        ],
    )
    auxiliary = _document(
        "auxiliary",
        [
            _block("a2", "paragraph", "Beta", 0, framework="auxiliary"),
            _block("a1", "paragraph", "Alpha", 1, framework="auxiliary"),
        ],
    )

    fused = fuse_documents(primary, [auxiliary])

    assert len(fused["fusion"]["reading_order_conflicts"]) == 1
    assert all(block["requires_review"] for block in fused["blocks"])


def test_fusion_rejects_different_source_bytes() -> None:
    primary = _document(
        "primary",
        [_block("p1", "paragraph", "A", 0, framework="primary")],
    )
    other_source = dict(SOURCE)
    other_source["sha256"] = "b" * 64
    auxiliary = _document(
        "auxiliary",
        [_block("a1", "paragraph", "A", 0, framework="auxiliary")],
        source=other_source,
    )

    with pytest.raises(ValueError, match="different source"):
        fuse_documents(primary, [auxiliary])
