from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft202012Validator

from pipeline.export.assets import materialize_markdown_assets
from pipeline.export.html_export import render_offline_html
from pipeline.export.unified import render_document_outputs
from pipeline.normalize.document import (
    _repair_inline_formula_syntax,
    _unicode_formula_semantics,
    normalize_document,
)
from pipeline.normalize.pdf_object_layer import (
    _classify_script_position,
    _logical_rtl,
    apply_pdf_object_layer,
    extract_portable_pdf_structure,
)
from pipeline.protocol import validate_document, validate_html
from pipeline.registry import load_adapter
from pipeline.validation.report import extract_formulas, formula_errors
from pipeline.validation.gold import evaluate_document_against_gold


ROOT = Path(__file__).resolve().parents[1]


def test_registry_loads_mineru() -> None:
    adapter = load_adapter("mineru", "3.4.4")
    assert adapter.version == "3.4.4"
    assert "hybrid-high" in adapter.capabilities()["modes"]


def test_registry_loads_opendataloader() -> None:
    adapter = load_adapter("opendataloader-pdf", "2.5.0")
    assert adapter.version == "2.5.0"
    assert adapter.capabilities()["default_mode"] == "local-fast"
    assert "local-cluster" in adapter.capabilities()["modes"]


def test_registry_loads_native_pdf_object_fallback(tmp_path: Path) -> None:
    from pypdf import PdfWriter

    adapter = load_adapter("native-pdf-object", "1.0.0")
    assert adapter.doctor()["ok"] is True
    source = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with source.open("wb") as stream:
        writer.write(stream)

    result = adapter.convert(source, tmp_path / "raw", "born-digital-safe")
    raw = json.loads(result.structured_path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "native-pdf-object-raw-v1"
    assert raw["blocks"] == []
    assert raw["pages"][0]["requires_ocr"] is True
    assert raw["facsimile"]["renderer"] == "PDFium"
    assert len(raw["facsimile"]["pages"][0]["png_sha256"]) == 64
    assert (tmp_path / "raw" / "facsimile" / "page-0001.png").is_file()
    assert result.elapsed_seconds >= 0


def test_registry_loads_resilient_local_pdf() -> None:
    adapter = load_adapter("resilient-local-pdf", "1.0.0")
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["primary"]["framework"] == "opendataloader-pdf"
    assert health["fallback"]["framework"] == "native-pdf-object"
    assert adapter.capabilities()["default_mode"] == "semantic-first-safe-fallback"


def test_registry_loads_docling_primary_resilient_candidate() -> None:
    adapter = load_adapter("resilient-local-pdf", "1.6.0")
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["primary"]["framework"] == "docling"
    assert health["primary"]["version"] == "2.115.0"
    assert health["primary_policy"] == "docling-2.115-semantic-primary"
    assert adapter.capabilities()["default_mode"] == "docling-primary-safe-fallback"
    assert adapter.version_info()["selection_contract"][
        "specialist_replaces_primary_automatically"
    ] is False


def test_registry_loads_adaptive_resilient_candidate() -> None:
    adapter = load_adapter("resilient-local-pdf", "1.7.0")
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["primary"]["framework"] == "opendataloader-pdf"
    assert health["adaptive_docling"]["framework"] == "docling"
    assert health["adaptive_docling"]["version"] == "2.115.0"
    assert health["primary_policy"] == (
        "gold-free-document-type-route-docling-scan-opendataloader-born-digital"
    )
    assert adapter.capabilities()["default_mode"] == "adaptive-document-type-route"
    contract = adapter.version_info()["selection_contract"]
    assert contract["all_pages_remain_in_scope"] is True
    assert contract["gold_used_at_runtime"] is False


def test_adaptive_resilient_route_is_gold_free_and_fails_closed() -> None:
    adapter = load_adapter("resilient-local-pdf", "1.7.0")
    born_digital = {
        "scan_candidate_pages": [],
        "scan_page_ratio": 0.0,
        "gold_used": False,
    }
    mixed = {
        "scan_candidate_pages": [2, 4],
        "scan_page_ratio": 0.5,
        "gold_used": False,
    }
    assert adapter._select_docling_primary(
        "adaptive-document-type-route", born_digital, ""
    ) is False
    assert adapter._select_docling_primary(
        "adaptive-document-type-route", mixed, ""
    ) is True
    assert adapter._select_docling_primary(
        "adaptive-document-type-route", {}, "probe failed"
    ) is True


def test_registry_loads_scan_paddle_primary_candidate_without_changing_v17() -> None:
    adapter = load_adapter("resilient-local-pdf", "1.8.0")
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["primary_policy"] == (
        "gold-free-scan-paddle-primary-docling-failure-closure"
    )
    assert health["adaptive_docling"]["version"] == "2.115.0"
    assert adapter.capabilities()["default_mode"] == "adaptive-document-type-route"
    contract = adapter.version_info()["selection_contract"]
    assert contract["paddle_failure_closes_to_docling"] is True
    assert contract["gold_used_at_runtime"] is False
    scan = {
        "scan_candidate_pages": [1, 2],
        "scan_page_ratio": 1.0,
        "gold_used": False,
    }
    assert adapter._select_docling_primary(
        "adaptive-document-type-route", scan, ""
    ) is False
    assert adapter._select_docling_primary(
        "adaptive-document-type-route", {}, "probe failed"
    ) is True

    old = load_adapter("resilient-local-pdf", "1.7.0")
    assert old._select_docling_primary(
        "adaptive-document-type-route", scan, ""
    ) is True


def test_adaptive_docling_editable_page_gate_and_budget(tmp_path: Path) -> None:
    adapter = load_adapter("resilient-local-pdf", "1.7.0")
    structured = tmp_path / "docling.json"
    structured.write_text(
        json.dumps(
            {
                "texts": [
                    {
                        "label": "paragraph",
                        "content_layer": "body",
                        "text": "Editable OCR body text on page one",
                        "prov": [{"page_no": 1}],
                    },
                    {
                        "label": "formula",
                        "content_layer": "body",
                        "text": r"\frac{1}{2}",
                        "prov": [{"page_no": 2}],
                    },
                ],
                "tables": [
                    {
                        "prov": [{"page_no": 3}],
                        "data": {
                            "table_cells": [
                                {"text": "structured table cell coverage"}
                            ]
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    profile = adapter._docling_editable_page_profile(structured, [1, 2, 3])
    assert profile["failed_pages"] == [2]
    assert profile["passed_pages"] == [1, 3]
    assert profile["gold_used"] is False
    assert adapter._whole_document_specialist_budget(
        page_count=20, elapsed_seconds=140
    )["allowed"] is True
    assert adapter._whole_document_specialist_budget(
        page_count=100, elapsed_seconds=1607
    )["allowed"] is False


def test_formula_structure() -> None:
    markdown = (
        "Inline $E=mc^2$ and \\(x^2\\).\n\n"
        "$$\\frac{a}{b}$$\n\n\\[\\sum_i x_i\\]"
    )
    formulas = extract_formulas(markdown)
    assert len(formulas) == 4
    assert formula_errors(formulas[0]["latex"]) == []
    assert "unbalanced_braces" in formula_errors(r"\\frac{a}{b")


def test_normalize_mineru_blocks(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("source", encoding="utf-8")
    raw = tmp_path / "content.json"
    raw.write_text(
        json.dumps(
            [
                {
                    "type": "text",
                    "text": "Energy is $E=mc^2$.",
                    "bbox": [1, 2, 3, 4],
                    "page_idx": 0,
                },
                {
                    "type": "equation",
                    "text": r"\frac{a}{b}",
                    "bbox": [10, 20, 30, 40],
                    "page_idx": 0,
                }
            ]
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="mineru",
        version="3.4.4",
        mode="hybrid-high",
        structured_path=raw,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="test",
    )
    validate_document(document)
    assert document["schema_version"] == "3.0.1"
    block = document["blocks"][0]
    assert block["bbox"] == [1.0, 2.0, 3.0, 4.0]
    assert block["type"] == "paragraph"
    assert block["confidence"] is None
    assert block["confidence_source"] == "unavailable"
    assert block["provenance"]["framework"] == "mineru"
    assert block["provenance"]["framework_version"] == "3.4.4"
    assert block["provenance"]["mode"] == "hybrid-high"
    formula = document["blocks"][1]
    assert formula["type"] == "formula"
    assert formula["latex"] == r"\frac{a}{b}"
    assert [item["reading_order"] for item in document["blocks"]] == [0, 1]


def test_normalize_opendataloader_preserves_assets_tables_and_lists(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    image_dir = raw_root / "source_images"
    image_dir.mkdir(parents=True)
    (image_dir / "first.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (image_dir / "second.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    structured = raw_root / "source.json"
    structured.write_text(
        json.dumps(
            {
                "kids": [
                    {
                        "type": "heading",
                        "page number": 1,
                        "bounding box": [1, 2, 30, 40],
                        "heading level": 2,
                        "content": "Results",
                    },
                    {
                        "type": "image",
                        "page number": 1,
                        "bounding box": [1, 50, 30, 80],
                        "source": "source_images/first.png",
                    },
                    {
                        "type": "list",
                        "page number": 1,
                        "bounding box": [1, 81, 30, 100],
                        "list items": [
                            {
                                "content": "Figure 1. First image.",
                                "kids": [
                                    {
                                        "type": "image",
                                        "page number": 1,
                                        "bounding box": [1, 101, 30, 130],
                                        "source": "source_images/second.png",
                                    }
                                ],
                            },
                            {
                                "content": "Figure 2. Second image.",
                                "kids": [],
                            },
                        ],
                    },
                    {
                        "type": "table",
                        "page number": 1,
                        "bounding box": [40, 50, 80, 100],
                        "rows": [
                            {
                                "row number": 1,
                                "cells": [
                                    {
                                        "column number": 1,
                                        "kids": [{"content": "A"}],
                                    },
                                    {
                                        "column number": 2,
                                        "kids": [{"content": "B"}],
                                    },
                                ],
                            },
                            {
                                "row number": 2,
                                "cells": [
                                    {
                                        "column number": 1,
                                        "kids": [{"content": "1"}],
                                    },
                                    {
                                        "column number": 2,
                                        "kids": [{"content": "2"}],
                                    },
                                ],
                            },
                        ],
                    },
                    {
                        "type": "list",
                        "page number": 1,
                        "bounding box": [1, 140, 30, 170],
                        "list items": [
                            {"content": "1. Keep order.", "kids": []},
                            {"content": "2. Keep symbols.", "kids": []},
                        ],
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="opendataloader-pdf",
        version="2.5.0",
        mode="local-fast",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="opendataloader",
        raw_root=raw_root,
    )
    validate_document(document)
    assert [block["type"] for block in document["blocks"]] == [
        "heading",
        "image",
        "image",
        "table",
        "list",
    ]
    assert document["blocks"][1]["description"] == "Figure 1. First image."
    assert document["blocks"][2]["description"] == "Figure 2. Second image."
    assert document["blocks"][2]["provenance"]["source_asset"] == (
        "source_images/second.png"
    )
    assert document["blocks"][3]["table"]["cells"] == [["A", "B"], ["1", "2"]]
    assert document["blocks"][4]["items"] == ["Keep order.", "Keep symbols."]


def test_normalize_opendataloader_flattens_semantic_text_block_containers(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    structured = tmp_path / "source.json"
    structured.write_text(
        json.dumps(
            {
                "kids": [
                    {
                        "type": "text block",
                        "page number": 1,
                        "content": None,
                        "kids": [
                            {
                                "type": "heading",
                                "page number": 1,
                                "heading level": 1,
                                "content": "Nested heading",
                            },
                            {
                                "type": "paragraph",
                                "page number": 1,
                                "content": "Nested paragraph",
                            },
                            {
                                "type": "table",
                                "page number": 1,
                                "rows": [
                                    {
                                        "row number": 1,
                                        "cells": [
                                            {
                                                "column number": 1,
                                                "kids": [{"content": "A"}],
                                            },
                                            {
                                                "column number": 2,
                                                "kids": [{"content": "B"}],
                                            },
                                        ],
                                    }
                                ],
                            },
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    document = normalize_document(
        source=source,
        framework="opendataloader-pdf",
        version="2.5.0",
        mode="local-fast",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="opendataloader-nested",
        raw_root=tmp_path,
    )

    validate_document(document)
    assert [block["type"] for block in document["blocks"]] == [
        "heading",
        "paragraph",
        "table",
    ]
    assert document["blocks"][0]["text"] == "Nested heading"
    assert document["blocks"][1]["text"] == "Nested paragraph"
    assert document["blocks"][2]["table"]["cells"] == [["A", "B"]]


def test_pdf_object_layer_enriches_links_styles_and_forms(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    blocks = [
        {
            "id": "p1-b1",
            "type": "paragraph",
            "page": 1,
            "reading_order": 0,
            "confidence": None,
            "confidence_source": "unavailable",
            "bbox": [0.0, 0.0, 120.0, 20.0],
            "text": "Styled link",
            "markdown": "Styled link",
            "provenance": {
                "framework": "opendataloader-pdf",
                "framework_version": "2.5.0",
                "mode": "local-fast",
                "page": 1,
                "raw_type": "paragraph",
            },
        }
    ]
    layer = {
        "status": "COMPLETED",
        "summary": {"pages": 1, "text_objects": 2},
        "acroform": {
            "fields": [
                {"name": "reviewer", "field_type": "/Tx", "value": "Ada"},
                {
                    "name": "interests",
                    "field_type": "/Ch",
                    "value": ["Math", "Music"],
                },
                {
                    "name": "approval-signature",
                    "field_type": "/Sig",
                    "value": {"/ByteRange": [0, 10, 20, 30]},
                },
            ]
        },
        "pages": [
            {
                "page": 1,
                "text_objects": [
                    {
                        "text": "Styled",
                        "bbox": [0.0, 0.0, 55.0, 20.0],
                        "styles": ["bold", "red"],
                        "fill_color": [192, 0, 0, 255],
                        "visibility_candidate": None,
                    },
                    {
                        "text": "link",
                        "bbox": [56.0, 0.0, 120.0, 20.0],
                        "styles": ["underline"],
                        "fill_color": [0, 0, 0, 255],
                        "visibility_candidate": None,
                    },
                ],
                "horizontal_lines": [],
                "links": [
                    {
                        "bbox": [0.0, 0.0, 120.0, 20.0],
                        "text": "Styled link",
                        "target": "https://example.invalid/styled",
                    }
                ],
                "form_fields": [
                    {
                        "bbox": [0.0, 22.0, 80.0, 36.0],
                        "name": "reviewer",
                        "value": "Ada",
                        "type": "text",
                    },
                    {
                        "bbox": [82.0, 22.0, 96.0, 36.0],
                        "name": "verified",
                        "value": True,
                        "type": "checkbox",
                    },
                ],
            }
        ],
    }

    summary = apply_pdf_object_layer(source, blocks, layer)

    assert summary["status"] == "COMPLETED"
    assert summary["links_enriched"] == 1
    assert summary["styled_blocks_enriched"] == 1
    assert summary["form_fields_added"] == 2
    assert summary["canonical_form_fields_added"] == 2
    assert blocks[0]["link"]["target"] == "https://example.invalid/styled"
    assert blocks[0]["rich_spans"][0]["styles"] == ["bold", "red"]
    assert blocks[0]["rich_spans"][1]["styles"] == ["underline"]
    assert [block.get("semantic_role") for block in blocks[1:]] == [
        "form_field",
        "form_field",
        "form_field",
        "signature_field",
    ]
    assert blocks[3]["text"] == "interests: Math, Music"
    assert blocks[4]["text"] == "approval-signature: signed"

    document = {
        "schema_version": "3.0.1",
        "run_id": "object-layer",
        "source": {
            "file_name": "source.pdf",
            "sha256": "1" * 64,
            "size_bytes": source.stat().st_size,
            "page_count": 1,
        },
        "recognition": {
            "framework": "opendataloader-pdf",
            "version": "2.5.0",
            "mode": "local-fast",
            "offline": True,
        },
        "blocks": blocks,
    }
    validate_document(document)
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    output_root = tmp_path / "output"
    output_root.mkdir()
    render_document_outputs(document, output_root, raw_root)
    rendered = (output_root / "document.html").read_text(encoding="utf-8")
    assert '<a href="https://example.invalid/styled">' in rendered
    assert "<strong>Styled</strong>" in rendered
    assert 'style="color:#c00000"' in rendered
    assert "<u>link</u>" in rendered
    assert '<input type="text" name="reviewer" value="Ada">' in rendered
    assert '<input type="checkbox" name="verified" checked>' in rendered


def test_portable_pdf_structure_preserves_text_annotation(tmp_path: Path) -> None:
    from pypdf import PdfWriter
    from pypdf.annotations import Text

    source = tmp_path / "annotation.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_annotation(
        page_number=0,
        annotation=Text(rect=(10, 20, 80, 60), text="Review this paragraph"),
    )
    with source.open("wb") as stream:
        writer.write(stream)

    result = extract_portable_pdf_structure(source)

    assert result["status"] == "COMPLETED"
    assert result["summary"]["annotations"] == 1
    annotation = result["pages"][0]["annotations"][0]
    assert annotation["subtype"] == "/Text"
    assert annotation["contents"] == "Review this paragraph"
    assert annotation["bbox"] == [10.0, 20.0, 80.0, 60.0]
    assert result["acroform"]["field_count"] == 0
    assert result["document_structure"]["structure_tree_present"] is False


def test_pdf_object_layer_adds_textual_annotation_block(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    blocks = [
        {
            "id": "p1-b1",
            "type": "paragraph",
            "page": 1,
            "reading_order": 0,
            "confidence": None,
            "confidence_source": "unavailable",
            "bbox": [0.0, 0.0, 120.0, 20.0],
            "text": "Body",
            "markdown": "Body",
            "provenance": {
                "framework": "opendataloader-pdf",
                "framework_version": "2.5.0",
                "mode": "local-fast",
                "page": 1,
            },
        }
    ]
    annotation = {
        "subtype": "/Text",
        "bbox": [5.0, 22.0, 25.0, 42.0],
        "contents": "Review this paragraph",
        "title": "Reviewer",
        "subject": "",
        "name": "note-1",
        "modified": "",
        "flags": 0,
        "color": [1, 1, 0],
        "action_type": "",
        "target": "",
    }
    layer = {
        "status": "COMPLETED",
        "summary": {"pages": 1, "annotations": 1},
        "pages": [
            {
                "page": 1,
                "text_objects": [],
                "horizontal_lines": [],
                "links": [],
                "form_fields": [],
                "annotations": [annotation],
            }
        ],
        "acroform": {"present": False, "field_count": 0, "fields": []},
        "document_structure": {"structure_tree_present": False},
        "attachments": [],
        "claim_boundary": "object facts only",
    }

    summary = apply_pdf_object_layer(source, blocks, layer)

    assert summary["annotation_blocks_added"] == 1
    assert summary["annotations"] == [{"page": 1, "items": [annotation]}]
    assert blocks[1]["semantic_role"] == "pdf_annotation"
    assert blocks[1]["text"] == "Review this paragraph"
    assert blocks[1]["pdf_annotation"]["subtype"] == "/Text"


def test_pdf_object_layer_rtl_and_unicode_formula_are_conservative() -> None:
    visual_arabic = ".ﻢﻟﺎﻌﻟﺎﺑ ﺎﺒﺣﺮﻣ :ﺔﻴﺑﺮﻌﻟﺍ"
    assert _logical_rtl(visual_arabic) == "العربية: مرحبا بالعالم."
    assert _logical_rtl("עברית כבר בסדר לוגי") is None

    visible = (
        "F01: ∫₀^∞ e^(−x²) dx = √π/2; "
        "H₂SO₄ + 2NaOH → Na₂SO₄ + 2H₂O; A⃗·B⃗ = |A||B|cos θ"
    )
    assert _unicode_formula_semantics(visible) == (
        r"\int_0^\infty e^{-x^2}\,dx=\frac{\sqrt{\pi}}{2}; "
        r"\mathrm{H_2SO_4}+2\mathrm{NaOH}\to"
        r"\mathrm{Na_2SO_4}+2\mathrm{H_2O}"
    )
    assert _unicode_formula_semantics("The integral is visually similar.") is None


def test_pdf_object_layer_rejects_transformed_font_false_scripts() -> None:
    objects = [
        {
            "text": "It",
            "font_size": 32.5,
            "bbox": [136.7, 526.3, 141.5, 529.1],
            "styles": [],
        },
        {
            "text": "occurs",
            "font_size": 38.06,
            "bbox": [146.8, 526.6, 165.5, 529.1],
            "styles": [],
        },
    ]
    _classify_script_position(objects)
    assert objects[0]["styles"] == []
    assert objects[1]["styles"] == []

    short_words = [
        {
            "text": "did",
            "font_size": 6.0,
            "bbox": [10.0, 16.0, 20.0, 20.0],
            "styles": [],
        },
        {
            "text": "indure",
            "font_size": 9.0,
            "bbox": [22.0, 10.0, 50.0, 20.0],
            "styles": [],
        },
    ]
    _classify_script_position(short_words)
    assert short_words[0]["styles"] == []

    genuine = [
        {
            "text": "H",
            "font_size": 9.0,
            "bbox": [292.7, 372.0, 297.8, 378.4],
            "styles": [],
        },
        {
            "text": "2",
            "font_size": 6.0,
            "bbox": [300.2, 368.0, 303.0, 372.3],
            "styles": [],
        },
    ]
    _classify_script_position(genuine)
    assert genuine[1]["styles"] == ["subscript"]


def test_pdf_object_layer_does_not_rewrite_multiline_style_blocks(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    text = "Alpha Beta Gamma Delta"
    blocks = [
        {
            "id": "p1-b1",
            "type": "paragraph",
            "page": 1,
            "reading_order": 0,
            "bbox": [0.0, 0.0, 100.0, 50.0],
            "text": text,
            "markdown": text,
            "provenance": {},
        }
    ]
    layer = {
        "status": "COMPLETED",
        "pages": [
            {
                "page": 1,
                "text_objects": [
                    {
                        "text": "Alpha Beta",
                        "bbox": [0.0, 35.0, 60.0, 45.0],
                        "styles": ["bold"],
                        "fill_color": [0, 0, 0, 255],
                        "visibility_candidate": None,
                    },
                    {
                        "text": "Gamma Delta",
                        "bbox": [0.0, 5.0, 65.0, 15.0],
                        "styles": [],
                        "fill_color": [0, 0, 0, 255],
                        "visibility_candidate": None,
                    },
                ],
                "links": [],
                "form_fields": [],
            }
        ],
    }

    summary = apply_pdf_object_layer(source, blocks, layer)

    assert summary["styled_blocks_enriched"] == 0
    assert blocks[0]["text"] == text
    assert "rich_spans" not in blocks[0]


def test_formula_repair_preserves_recognizer_source(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    structured = tmp_path / "content.json"
    structured.write_text(
        json.dumps(
            [
                {
                    "type": "equation",
                    "text": r"\int_0^1 x^2 dx = ^{1 / 3}",
                    "page_idx": 0,
                }
            ]
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="mineru",
        version="3.4.4",
        mode="hybrid-high",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="formula-repair",
    )
    validate_document(document)
    formula = document["blocks"][0]
    assert formula["latex"] == r"\int_0^1 x^2 dx = \frac{1}{3}"
    assert formula["latex_source"] == r"\int_0^1 x^2 dx = ^{1 / 3}"
    assert formula["formula_repairs"] == [
        "rhs-orphan-exponent-to-fraction"
    ]
    assert formula["natural_language"]["requires_review"] is True


def test_inline_formula_repair_makes_literal_text_underscore_renderable(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    structured = tmp_path / "content.json"
    structured.write_text(
        json.dumps(
            [
                {
                    "type": "text",
                    "text": r"Let me clean the $\underline{\text{_____}}$.",
                    "page_idx": 0,
                }
            ]
        ),
        encoding="utf-8",
    )

    document = normalize_document(
        source=source,
        framework="mineru",
        version="3.4.4",
        mode="hybrid-high",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="inline-formula-repair",
    )

    paragraph = document["blocks"][0]
    assert r"\underline{\text{\_\_\_\_\_}}" in paragraph["markdown"]
    assert paragraph["inline_formula_repairs"] == [
        "escape-literal-underscores-inside-text"
    ]


def test_table_ocr_n_to_repair_preserves_word_spacing() -> None:
    blocks = [
        {
            "type": "table",
            "table": {
                "cells": [["+.20\\nto 157.78/$1"]],
                "markdown": "| Value |\n| --- |\n| +.20\\nto 157.78/$1 |",
                "tsv": "+.20\\nto 157.78/$1",
                "spans": [],
            },
        }
    ]

    _repair_inline_formula_syntax(blocks)

    assert blocks[0]["table"]["cells"] == [["+.20 to 157.78/$1"]]
    assert "+.20 to 157.78/$1" in blocks[0]["table"]["markdown"]


def test_unified_outputs_are_traceable_and_offline(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    document = {
        "schema_version": "3.0.1",
        "run_id": "traceable",
        "source": {
            "file_name": "sample.pdf",
            "sha256": "0" * 64,
            "size_bytes": 1,
            "page_count": 1,
        },
        "recognition": {
            "framework": "mineru",
            "version": "3.4.4",
            "mode": "hybrid-high",
            "offline": True,
        },
        "blocks": [
            {
                "id": "p1-b1",
                "type": "paragraph",
                "page": 1,
                "reading_order": 0,
                "confidence": None,
                "confidence_source": "unavailable",
                "bbox": [1.0, 2.0, 3.0, 4.0],
                "text": "A paragraph.",
                "markdown": "A paragraph.",
                "provenance": {
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "hybrid-high",
                    "page": 1,
                    "raw_type": "text",
                },
            },
            {
                "id": "p1-b2",
                "type": "formula",
                "page": 1,
                "reading_order": 1,
                "confidence": 0.98,
                "confidence_source": "model",
                "bbox": None,
                "latex": r"x^2+y^2",
                "markdown": "\\[\nx^2+y^2\n\\]",
                "provenance": {
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "hybrid-high",
                    "page": 1,
                    "raw_type": "equation",
                },
            },
        ],
    }
    validate_document(document)
    render_document_outputs(document, tmp_path, raw_root)
    validate_html(
        document,
        (tmp_path / "document.html").read_text(encoding="utf-8"),
    )
    html_value = (tmp_path / "document.html").read_text(encoding="utf-8")
    assert "script-src 'self' 'unsafe-inline'" in html_value
    assert "font-src 'self' data:" in html_value
    assert (tmp_path / "document.txt").read_text(encoding="utf-8") == (
        "A paragraph.\n\n公式（LaTeX）：x^2+y^2\n"
    )


def test_docling_body_order_maps_headers_lists_and_images(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    image = raw_root / "assets" / "figure.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    structured = raw_root / "source.json"
    structured.write_text(
        json.dumps(
            {
                "body": {
                    "children": [
                        {"$ref": "#/texts/0"},
                        {"$ref": "#/texts/1"},
                        {"$ref": "#/groups/0"},
                        {"$ref": "#/pictures/0"},
                    ]
                },
                "texts": [
                    {"label": "page_header", "text": "Repeated header"},
                    {
                        "label": "section_header",
                        "text": "Section",
                        "level": 2,
                        "prov": [{"page_no": 1, "bbox": {"l": 1, "b": 2, "r": 3, "t": 4}}],
                    },
                    {"label": "list_item", "text": "One", "prov": [{"page_no": 1}]},
                    {"label": "list_item", "text": "Two", "prov": [{"page_no": 1}]},
                    {"label": "caption", "text": "A figure", "prov": [{"page_no": 1}]},
                    {"label": "text", "text": "Inside image", "prov": [{"page_no": 1}]},
                ],
                "groups": [
                    {
                        "label": "list",
                        "children": [
                            {"$ref": "#/texts/2"},
                            {"$ref": "#/texts/3"},
                        ],
                    }
                ],
                "pictures": [
                    {
                        "label": "picture",
                        "children": [
                            {"$ref": "#/texts/4"},
                            {"$ref": "#/texts/5"},
                        ],
                        "captions": [{"$ref": "#/texts/4"}],
                        "prov": [{"page_no": 1}],
                        "image": {"uri": str(image)},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="docling",
        version="2.114.0",
        mode="standard-accurate",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="docling",
        raw_root=raw_root,
    )
    validate_document(document)
    assert [block["type"] for block in document["blocks"]] == [
        "heading",
        "list",
        "image",
    ]
    assert document["blocks"][0]["level"] == 2
    assert document["blocks"][1]["items"] == ["One", "Two"]
    assert document["blocks"][2]["image"]["caption"] == "A figure"
    assert document["blocks"][2]["embedded_text"] == "Inside image"
    assert document["blocks"][2]["provenance"]["source_asset"] == (
        "assets/figure.png"
    )


def test_resilient_v16_normalizes_docling_as_semantic_primary(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    structured_root = raw_root / "docling-primary"
    structured_root.mkdir(parents=True)
    (raw_root / "conversion-route.json").write_text(
        json.dumps(
            {
                "schema_version": "resilient-local-pdf-route-v3",
                "selected": "docling",
                "primary": "docling@2.115.0/standard-accurate",
                "fallback": (
                    "opendataloader-pdf@2.5.0/local-fast -> "
                    "native-pdf-object@1.0.0/born-digital-safe"
                ),
                "gold_used": False,
                "semantic_candidate_replacement": False,
            }
        ),
        encoding="utf-8",
    )
    structured = structured_root / "source.json"
    structured.write_text(
        json.dumps(
            {
                "body": {
                    "children": [
                        {"$ref": "#/texts/0"},
                        {"$ref": "#/tables/0"},
                    ]
                },
                "texts": [
                    {
                        "label": "text",
                        "text": "Docling remains the primary fact.",
                        "prov": [{"page_no": 1}],
                    }
                ],
                "tables": [
                    {
                        "label": "table",
                        "data": {
                            "table_cells": [
                                {"text": "A", "start_row_offset_idx": 0, "start_col_offset_idx": 0},
                                {"text": "1", "start_row_offset_idx": 1, "start_col_offset_idx": 0},
                            ],
                            "num_rows": 2,
                            "num_cols": 1,
                        },
                        "prov": [{"page_no": 1}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="resilient-local-pdf",
        version="1.6.0",
        mode="docling-primary-safe-fallback",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="resilient-v16-docling-primary",
        raw_root=raw_root,
    )
    validate_document(document)
    assert [block["type"] for block in document["blocks"]] == [
        "paragraph",
        "table",
    ]
    assert document["blocks"][0]["text"] == "Docling remains the primary fact."
    assert document["blocks"][0]["provenance"]["framework"] == "docling"
    assert document["blocks"][0]["provenance"]["framework_version"] == "2.115.0"
    assert document["recognition"]["framework"] == "resilient-local-pdf"
    assert document["conversion_route"]["selected"] == "docling"
    assert document["conversion_route"]["semantic_candidate_replacement"] is False


def test_normalize_mineru_v2_preserves_inline_math_visual_description_and_table(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    image = raw_root / "images" / "figure.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    structured = raw_root / "source_content_list_v2.json"
    structured.write_text(
        json.dumps(
            [
                [
                    {
                        "type": "paragraph",
                        "content": {
                            "paragraph_content": [
                                {"type": "text", "content": "Energy is "},
                                {"type": "equation_inline", "content": "E=mc^2"},
                                {"type": "text", "content": "."},
                            ]
                        },
                        "bbox": [1, 2, 3, 4],
                    },
                    {
                        "type": "image",
                        "content": {
                            "image_source": {"path": "images/figure.png"},
                            "content": "A red arrow points to a blue circle.",
                            "image_caption": ["Figure 1"],
                        },
                        "sub_type": "diagram",
                        "bbox": [5, 6, 7, 8],
                    },
                    {
                        "type": "table",
                        "content": {
                            "html": (
                                "<table><tr><th>A</th><th>B</th></tr>"
                                "<tr><td>1</td><td>2</td></tr></table>"
                            )
                        },
                        "bbox": [9, 10, 11, 12],
                    },
                ]
            ]
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="mineru",
        version="3.4.4",
        mode="vlm-engine",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="mineru-v2",
        raw_root=raw_root,
    )
    validate_document(document)
    assert [item["type"] for item in document["blocks"]] == [
        "paragraph",
        "image",
        "table",
    ]
    assert document["blocks"][0]["markdown"] == "Energy is $E=mc^2$."
    assert document["blocks"][0]["inline_formulas"] == ["E=mc^2"]
    assert document["blocks"][1]["description"] == (
        "A red arrow points to a blue circle."
    )
    assert document["blocks"][1]["semantic_role"] == "diagram"
    assert document["blocks"][1]["provenance"]["source_asset"] == (
        "images/figure.png"
    )
    assert document["blocks"][2]["table"]["cells"] == [["A", "B"], ["1", "2"]]
    assert all(item["natural_language"]["text"] for item in document["blocks"])


def test_normalize_mineru_image_overflow_is_lossless_and_block_scoped(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    long_description = "visible-token " * 900
    long_caption = "caption-token " * 900
    structured = raw_root / "source_content_list_v2.json"
    structured.write_text(
        json.dumps(
            [[
                {
                    "type": "image",
                    "content": {
                        "content": long_description,
                        "image_caption": [long_caption],
                    },
                    "bbox": [1, 2, 30, 40],
                },
                {
                    "type": "paragraph",
                    "content": {"paragraph_content": "still represented"},
                    "bbox": [1, 50, 30, 60],
                },
            ]]
        ),
        encoding="utf-8",
    )

    document = normalize_document(
        source=source,
        framework="mineru",
        version="3.4.4",
        mode="vlm-engine",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="mineru-image-overflow",
        raw_root=raw_root,
    )
    validate_document(document)

    image = document["blocks"][0]
    assert len(image["image"]["alt"]) <= 1000
    assert len(image["image"]["caption"]) <= 8000
    assert image["description"] == long_description.strip()
    assert image["provider_image_content"] == long_description.strip()
    assert image["image_caption_full"] == long_caption.strip()
    assert image["requires_review"] is True
    guard = image["provenance"]["image_text_protocol_guard"]
    assert guard["alt_truncated"] is True
    assert guard["caption_truncated"] is True
    assert guard["gold_used"] is False
    assert len(guard["alt_source_sha256"]) == 64
    assert document["blocks"][1]["text"] == "still represented"

    output_root = tmp_path / "output"
    output_root.mkdir()
    render_document_outputs(document, output_root, raw_root)
    markdown = (output_root / "document.md").read_text(encoding="utf-8")
    plain_text = (output_root / "document.txt").read_text(encoding="utf-8")
    rendered_html = (output_root / "document.html").read_text(encoding="utf-8")
    assert f"![{image['image']['alt']}]()" in markdown
    assert long_description.strip() in plain_text
    validate_html(document, rendered_html)


def test_normalize_paddle_parsing_results_preserves_order_scores_and_tables(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    structured = raw_root / "_falconest_paddle_pages.json"
    page = {
        "page_index": 0,
        "parsing_res_list": [
            {
                "block_label": "paragraph_title",
                "block_content": "## Heading",
                "block_bbox": [1, 2, 3, 4],
                "block_id": 0,
                "block_order": 1,
            },
            {
                "block_label": "text",
                "block_content": "Formula: $E=mc^2$",
                "block_bbox": [5, 6, 7, 8],
                "block_id": 1,
                "block_order": 2,
            },
            {
                "block_label": "table",
                "block_content": (
                    "<table><tr><td>Model</td><td>Score</td></tr>"
                    "<tr><td>A</td><td>1</td></tr></table>"
                ),
                "block_bbox": [9, 10, 11, 12],
                "block_id": 2,
                "block_order": None,
            },
        ],
        "layout_det_res": {
            "boxes": [
                {
                    "label": "paragraph_title",
                    "score": 0.9,
                    "coordinate": [1, 2, 3, 4],
                },
                {
                    "label": "text",
                    "score": 0.8,
                    "coordinate": [5, 6, 7, 8],
                },
                {
                    "label": "table",
                    "score": 0.95,
                    "coordinate": [9, 10, 11, 12],
                },
            ]
        },
    }
    structured.write_text(
        json.dumps({"paddleocr_vl_pages": [page]}), encoding="utf-8"
    )
    document = normalize_document(
        source=source,
        framework="paddleocr-vl",
        version="3.4.0",
        mode="paddle-vl",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1,
        run_id="paddle",
        raw_root=raw_root,
    )
    validate_document(document)
    assert [item["type"] for item in document["blocks"]] == [
        "heading",
        "paragraph",
        "table",
    ]
    assert [item["confidence"] for item in document["blocks"]] == [0.9, 0.8, 0.95]
    assert document["blocks"][2]["table"]["cells"] == [
        ["Model", "Score"],
        ["A", "1"],
    ]
    assert document["blocks"][1]["natural_language"]["text"].startswith("Formula:")


def test_resilient_formula_specialist_appends_without_replacing_primary(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    raw_root = tmp_path / "raw"
    primary_root = raw_root / "opendataloader"
    specialist_root = raw_root / "paddle-formula-specialist"
    primary_root.mkdir(parents=True)
    specialist_root.mkdir(parents=True)
    structured = primary_root / "source.json"
    structured.write_text(
        json.dumps(
            {
                "kids": [
                    {
                        "type": "paragraph",
                        "page number": 1,
                        "content": "Primary paragraph remains authoritative.",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (raw_root / "conversion-route.json").write_text(
        json.dumps(
            {
                "selected": "opendataloader-pdf",
                "formula_specialist_requested": True,
                "formula_specialist_completed": True,
            }
        ),
        encoding="utf-8",
    )
    (specialist_root / "_falconest_paddle_pages.json").write_text(
        json.dumps(
            {
                "paddleocr_vl_pages": [
                    {
                        "page_index": 0,
                        "parsing_res_list": [
                            {
                                "block_label": "formula",
                                "block_content": r"\begin{bmatrix}A&B\\0&D\end{bmatrix}",
                                "block_bbox": [10, 20, 100, 60],
                                "block_id": 7,
                                "block_order": 2,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=source,
        framework="resilient-local-pdf",
        version="1.2.0",
        mode="semantic-first-formula-specialist",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=2,
        run_id="resilient-formula-specialist",
        raw_root=raw_root,
    )
    validate_document(document)
    assert document["blocks"][0]["text"] == "Primary paragraph remains authoritative."
    formula = document["blocks"][1]
    assert formula["type"] == "formula"
    assert formula["semantic_role"] == "formula_specialist_supplement"
    assert formula["requires_review"] is True
    assert formula["provenance"]["fusion_policy"] == (
        "append-without-primary-replacement"
    )
    assert document["formula_specialist"]["formula_blocks_added"] == 1


def test_gold_evaluator_reports_text_formula_table_and_image_metrics() -> None:
    document = {
        "source": {"sha256": "a" * 64},
        "blocks": [
            {
                "type": "paragraph",
                "text": "Exact text",
                "inline_formulas": [r"E=mc^2"],
            },
            {"type": "formula", "latex": r"x^2"},
            {
                "type": "table",
                "table": {"cells": [["A"], ["1"]], "tsv": "A\n1"},
            },
            {
                "type": "image",
                "description": "A red arrow points right",
                "image": {"alt": "A red arrow points right", "caption": ""},
                "natural_language": {
                    "text": "A red arrow points right",
                    "source": "model",
                },
            },
        ],
    }
    gold = {
        "schema_version": "1.0",
        "source_sha256": "a" * 64,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {
                        "id": "g1",
                        "type": "paragraph",
                        "reading_order": 0,
                        "text": "Exact text",
                        "inline_formulas": [r"E=mc^2"],
                    },
                    {
                        "id": "g2",
                        "type": "formula",
                        "reading_order": 1,
                        "latex": r"x^2",
                    },
                    {
                        "id": "g3",
                        "type": "table",
                        "reading_order": 2,
                        "table": {"cells": [["A"], ["1"]], "tsv": "A\n1"},
                    },
                    {
                        "id": "g4",
                        "type": "image",
                        "reading_order": 3,
                        "description": "A red arrow points right",
                        "image": {
                            "required_facts": ["red arrow", "points right"],
                            "forbidden_facts": ["points left"],
                        },
                    },
                ],
            }
        ],
    }
    result = evaluate_document_against_gold(document, gold)
    assert result["text"]["cer"] == 0
    assert result["formulas"]["exact_rate"] == 1
    assert result["formulas"]["edit_similarity"] == 1
    assert result["formulas"]["inline_exact_rate"] == 1
    assert result["tables"]["cell_exact_rate"] == 1
    assert result["images"]["required_fact_recall"] == 1
    assert result["images"]["forbidden_fact_hits"] == 0


def test_gold_formula_metric_ignores_presentation_only_latex() -> None:
    document = {
        "source": {"sha256": "b" * 64},
        "blocks": [
            {
                "type": "formula",
                "latex": (
                    r"\mathrm{Q}=\left[\begin{array}{cc}"
                    r"0&-1\\1&0\end{array}\right]"
                ),
            }
        ],
    }
    gold = {
        "schema_version": "1.0",
        "source_sha256": "b" * 64,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {
                        "id": "g1",
                        "type": "formula",
                        "reading_order": 0,
                        "latex": r"Q=\begin{bmatrix}0&-1\\1&0\end{bmatrix}",
                    }
                ],
            }
        ],
    }
    result = evaluate_document_against_gold(document, gold)
    assert result["formulas"]["exact_rate"] == 1
    assert result["formulas"]["literal_exact_rate"] == 0


def test_gold_image_facts_align_around_extra_picture_blocks() -> None:
    document = {
        "source": {"sha256": "c" * 64},
        "blocks": [
            {
                "type": "image",
                "natural_language": {
                    "text": "An unrelated equation crop",
                    "source": "model",
                },
            },
            {
                "type": "image",
                "natural_language": {
                    "text": "A red arrow points right",
                    "source": "model",
                },
            },
        ],
    }
    gold = {
        "schema_version": "1.0",
        "source_sha256": "c" * 64,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {
                        "id": "g1",
                        "type": "image",
                        "reading_order": 0,
                        "image": {
                            "required_facts": ["red arrow", "points right"],
                            "forbidden_facts": ["points left"],
                        },
                    }
                ],
            }
        ],
    }
    result = evaluate_document_against_gold(document, gold)
    assert result["images"]["required_fact_recall"] == 1
    assert result["images"]["aligned_images"] == 1


def test_synthetic_benchmark_gold_files_match_schema_and_sources() -> None:
    schema = json.loads(
        (ROOT / "benchmarks" / "gold.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema)
    case_root = ROOT / "benchmarks" / "cases"
    case_names = [
        "mixed-content-born-digital",
        "mixed-content-scanned",
        "mixed-content-degraded",
        "paddle-diagnostic-page-1",
    ]
    for case_name in case_names:
        case_dir = case_root / case_name
        gold = json.loads((case_dir / "gold.json").read_text(encoding="utf-8"))
        validator.validate(gold)
        digest = sha256((case_dir / "source.pdf").read_bytes()).hexdigest()
        assert digest == gold["source_sha256"]


def test_html_uses_local_katex(tmp_path: Path) -> None:
    markdown = tmp_path / "document.md"
    markdown.write_text("Formula $x^2$ and \\(y^2\\).", encoding="utf-8")
    output = tmp_path / "document.html"
    assets = tmp_path / "assets"
    render_offline_html(markdown, output, assets)
    value = output.read_text(encoding="utf-8")
    assert "cdn.jsdelivr" not in value
    assert "assets/vendor/katex/katex.min.js" in value
    assert "invalidEmptyMathMLSpacing" in value
    assert 'String(name).toLowerCase() === "columnspacing"' in value
    assert "\\(y^2\\)" in value
    assert (assets / "vendor" / "katex" / "katex.min.js").is_file()


def test_markdown_assets_are_copied_and_rewritten(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    (raw / "images").mkdir(parents=True)
    (raw / "images" / "figure.png").write_bytes(b"png")
    source = raw / "document.md"
    source.write_text("![Figure](images/figure.png)", encoding="utf-8")
    target = tmp_path / "document.md"
    assets = tmp_path / "assets"
    materialize_markdown_assets(source, target, raw, assets)
    copied = list((assets / "content").glob("*-figure.png"))
    assert len(copied) == 1
    assert f"assets/content/{copied[0].name}" in target.read_text(encoding="utf-8")
    assert copied[0].read_bytes() == b"png"
