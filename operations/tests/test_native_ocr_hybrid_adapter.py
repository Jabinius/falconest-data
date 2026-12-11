from __future__ import annotations

import json
from pathlib import Path

from pipeline.adapters.native_ocr_hybrid import NativeOcrHybridAdapter
from pipeline.normalize.document import normalize_document
from pipeline.registry import load_adapter


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "benchmarks" / "challenges" / "pdf-richtext-adversarial-v1.2" / "pdfs" / "mixed-script-adversarial-13.pdf"


def test_native_ocr_hybrid_is_registered_and_cpu_only() -> None:
    adapter = load_adapter("native-ocr-hybrid", "1.0.0")
    assert isinstance(adapter, NativeOcrHybridAdapter)
    assert adapter.manifest["default_mode"] == "native-first-cpu-ocr-fallback"
    assert adapter.manifest["promotion"]["score_eligible"] is False
    assert adapter.doctor()["routes"] == {"native_pdf_layout": True, "rapidocr_cpu": True}


def test_native_ocr_hybrid_normalizes_route_metadata_without_replacing_source_text(tmp_path: Path) -> None:
    native_page = {
        "page_index": 0,
        "width": 612,
        "height": 792,
        "route": "native_pdf_layout",
        "route_reason": "visible_text_layer",
        "input_modality": "native-pdf-text-layer",
        "native_probe": {"usable": True, "visible_characters": 11, "visible_fragments": 1},
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "Native text",
                "block_bbox": [10, 10, 100, 24],
                "block_order": 0,
                "block_id": "native-p1-b1",
                "source_route": "native_pdf_layout",
                "native_source_bbox": [10, 10, 100, 24],
            }
        ],
    }
    ocr_page = {
        "page_index": 1,
        "width": 1200,
        "height": 1600,
        "route": "rapidocr_cpu",
        "route_reason": "no_visible_text_layer",
        "input_modality": "raster-facsimile",
        "native_probe": {"usable": False, "visible_characters": 0, "visible_fragments": 0},
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "OCR fallback",
                "block_bbox": [2, 4, 120, 28],
                "block_order": 0,
                "block_id": "rapidocr-p2-b1",
                "score": 0.93,
            }
        ],
    }
    structured = tmp_path / "hybrid.json"
    structured.write_text(json.dumps({"hybrid_pdf_pages": [native_page, ocr_page]}, ensure_ascii=False), encoding="utf-8")
    document = normalize_document(
        source=SOURCE,
        framework="native-ocr-hybrid",
        version="1.0.0",
        mode="native-first-cpu-ocr-fallback",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="native-ocr-hybrid-test",
        raw_root=tmp_path,
    )
    assert [block["text"] for block in document["blocks"]] == ["Native text", "OCR fallback"]
    assert document["blocks"][0]["route"] == "native_pdf_layout"
    assert document["blocks"][0]["source_route"] == "native_pdf_layout"
    assert document["blocks"][0]["native_source_bbox"] == [10, 10, 100, 24]
    assert document["blocks"][1]["route"] == "rapidocr_cpu"
    assert all("\ufffd" not in str(block) for block in document["blocks"])


def test_sparse_text_layer_with_large_raster_is_sent_to_ocr() -> None:
    page = {
        "page_index": 0,
        "width": 1000,
        "height": 1000,
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "7",
                "block_bbox": [20, 20, 30, 35],
                "block_id": "page-number",
            },
            {
                "block_label": "image",
                "block_content": "",
                "block_bbox": [0, 0, 1000, 900],
                "block_id": "raster-page",
            },
        ],
    }
    use_native, reason, probe = NativeOcrHybridAdapter._native_route_decision(page)
    assert use_native is False
    assert reason == "sparse_text_layer_with_large_raster"
    assert probe["visible_characters"] == 1
    assert probe["image_area_ratio"] == 0.9


def test_native_overlay_preserves_only_native_text_outside_raster() -> None:
    native_page = {
        "page_index": 0,
        "width": 1000,
        "height": 1000,
        "parsing_res_list": [
            {
                "block_label": "image",
                "block_content": "",
                "block_bbox": [0, 0, 1000, 900],
                "block_id": "page-raster",
            },
            {
                "block_label": "text",
                "block_content": "Page 7",
                "block_bbox": [20, 930, 100, 955],
                "block_id": "native-page-number",
            },
            {
                "block_label": "text",
                "block_content": "OCR stub",
                "block_bbox": [30, 100, 180, 125],
                "block_id": "native-inside-raster",
            },
        ],
    }
    ocr_page = {
        "page_index": 0,
        "width": 2000,
        "height": 2000,
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "Body from OCR",
                "block_bbox": [200, 220, 800, 280],
                "block_id": "ocr-body",
            }
        ],
    }
    merged = NativeOcrHybridAdapter._merge_native_overlay(native_page, ocr_page)
    overlay = merged["native_overlay"]
    assert overlay["retained_blocks"] == 1
    assert overlay["rejected_inside_raster"] == 1
    assert overlay["candidate_only"] is True
    retained = overlay["blocks"][0]
    assert retained["block_content"] == "Page 7"
    assert retained["source_route"] == "native_pdf_layout"
    assert retained["native_source_bbox"] == [20, 930, 100, 955]
    assert retained["block_bbox"] == [40.0, 1860.0, 200.0, 1910.0]


def test_native_overlay_deduplicates_ocr_text() -> None:
    native_page = {
        "page_index": 0,
        "width": 100,
        "height": 100,
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "Same caption",
                "block_bbox": [2, 90, 40, 98],
            }
        ],
    }
    ocr_page = {
        "page_index": 0,
        "width": 100,
        "height": 100,
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "Same caption",
                "block_bbox": [2, 90, 40, 98],
            }
        ],
    }
    merged = NativeOcrHybridAdapter._merge_native_overlay(native_page, ocr_page)
    assert merged["native_overlay"]["retained_blocks"] == 0
    assert merged["native_overlay"]["rejected_duplicate"] == 1
    assert len(merged["parsing_res_list"]) == 1


def test_dense_text_layer_remains_native_even_with_small_figure() -> None:
    page = {
        "page_index": 0,
        "width": 1000,
        "height": 1000,
        "parsing_res_list": [
            {
                "block_label": "text",
                "block_content": "A sufficiently long selectable paragraph " * 10,
                "block_bbox": [50, 50, 950, 700],
                "block_id": "text-body",
            },
            {
                "block_label": "image",
                "block_content": "",
                "block_bbox": [100, 760, 300, 900],
                "block_id": "small-figure",
            },
        ],
    }
    use_native, reason, probe = NativeOcrHybridAdapter._native_route_decision(page)
    assert use_native is True
    assert reason == "visible_text_layer"
    assert probe["sparse_text_layer"] is False


def test_repeated_headers_are_linked_as_review_only_cross_page_table() -> None:
    pages = [
        {
            "page_index": 0,
            "parsing_res_list": [
                {
                    "block_label": "table",
                    "table_rows": [["ID", "Status"], ["R001", "PASS"]],
                    "block_content": "<table><tr><td>ID</td><td>Status</td></tr></table>",
                }
            ],
        },
        {
            "page_index": 1,
            "parsing_res_list": [
                {
                    "block_label": "table",
                    "table_rows": [["ID", "Status"], ["R002", "REVIEW"]],
                    "block_content": "<table><tr><td>ID</td><td>Status</td></tr></table>",
                }
            ],
        },
    ]
    NativeOcrHybridAdapter._annotate_cross_page_tables(pages)
    first = pages[0]["parsing_res_list"][0]["cross_page_table"]
    second = pages[1]["parsing_res_list"][0]["cross_page_table"]
    assert first["id"] == second["id"]
    assert first["part"] == 1 and second["part"] == 2
    assert first["continues_to_page"] == 2
    assert second["continues_from_page"] == 1
    assert first["candidate_only"] is second["candidate_only"] is True
    assert first["requires_review"] is second["requires_review"] is True


def test_cross_page_native_html_keeps_table_markup_and_link(tmp_path: Path) -> None:
    source = ROOT / "benchmarks" / "challenges" / "pdf-richtext-adversarial-v1.2" / "pdfs" / "cross-page-table-4.pdf"
    adapter = load_adapter("native-ocr-hybrid", "1.0.0")
    result = adapter.convert(source, tmp_path / "run", "native-first-cpu-ocr-fallback")
    html_value = (tmp_path / "run" / "cross-page-table-4.html").read_text(encoding="utf-8")
    assert '<div data-block-type="table"' in html_value
    assert "data-cross-page-table=\"cross-page-table-p0001-01\"" in html_value
    assert "&lt;table&gt;" not in html_value
