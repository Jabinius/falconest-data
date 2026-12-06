from __future__ import annotations

import json
from pathlib import Path

from pipeline.adapters.rapidocr import RapidOCRAdapter
from pipeline.normalize.document import normalize_document
from pipeline.registry import load_adapter


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (
    ROOT
    / "benchmarks"
    / "challenges"
    / "pdf-richtext-adversarial-v1.2"
    / "pdfs"
    / "cross-page-table-4.pdf"
)


class _FakeResult:
    txts = ["Alpha"]
    boxes = [[(2, 4), (12, 4), (12, 14), (2, 14)]]
    scores = [0.91]
    img = None


def test_rapidocr_adapter_is_registered_as_cpu_candidate() -> None:
    adapter = load_adapter("rapidocr", "3.9.2")
    assert isinstance(adapter, RapidOCRAdapter)
    assert adapter.manifest["default_mode"] == "cpu-raster-ocr"
    assert adapter.manifest["promotion"]["score_eligible"] is False
    assert adapter.doctor()["ok"] is True


def test_rapidocr_page_result_is_normalizer_compatible(tmp_path: Path) -> None:
    adapter = load_adapter("rapidocr", "3.9.2")
    assert adapter._join_line_text(
        [{"block_content": "跨頁表格：設備盤點"}, {"block_content": "Cross-page equipment inventory"}]
    ) == "跨頁表格：設備盤點 / Cross-page equipment inventory"
    result = adapter._page_result(lambda _: _FakeResult(), tmp_path / "page.png", 2)
    assert result["page_index"] == 1
    assert result["text"] == "Alpha"
    assert result["parsing_res_list"][0]["block_bbox"] == [2.0, 4.0, 12.0, 14.0]
    assert result["ocr_detections"][0]["block_polygon"] == [2.0, 4.0, 12.0, 4.0, 12.0, 14.0, 2.0, 14.0]

    raw = tmp_path / "rapidocr-pages.json"
    raw.write_text(
        json.dumps({"rapidocr_pages": [result]}, ensure_ascii=False),
        encoding="utf-8",
    )
    document = normalize_document(
        source=SOURCE,
        framework="rapidocr",
        version="3.9.2",
        mode="cpu-raster-ocr",
        structured_path=raw,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="rapidocr-test",
        raw_root=tmp_path,
    )
    assert len(document["blocks"]) == 1
    block = document["blocks"][0]
    assert block["provenance"]["framework"] == "rapidocr"
    assert block["bbox"] == [2.0, 4.0, 12.0, 14.0]
    assert block["confidence"] == 0.91
    assert document["blocks"][0]["natural_language"]["text"] == "Alpha"


def test_rapidocr_geometry_candidate_builds_a_table_without_dropping_source_boxes() -> None:
    detections = []
    for row_index in range(6):
        for column_index, value in enumerate(("ID", "Name", "Qty", "Status")):
            x = float(column_index * 100)
            y = float(row_index * 20)
            detections.append(
                {
                    "block_label": "text",
                    "block_content": value if row_index == 0 else f"{value}-{row_index}",
                    "block_bbox": [x, y, x + 40.0, y + 10.0],
                    "block_order": row_index * 4 + column_index,
                    "block_id": f"det-{row_index}-{column_index}",
                    "score": 0.9,
                }
            )

    table = RapidOCRAdapter._table_candidate(detections)
    assert table is not None
    assert table["block_label"] == "table"
    assert len(table["table_rows"]) == 6
    assert len(table["table_rows"][0]) == 4
    assert len(table["source_detection_ids"]) == 24
    assert "<table>" in table["block_content"]


def test_rapidocr_raster_grid_candidate_recovers_visible_table_without_gold() -> None:
    adapter = load_adapter("rapidocr", "3.9.2")
    public_run = (
        ROOT
        / "benchmarks"
        / "runs"
        / "native-ocr-hybrid-public-gap-20260807-v1"
        / "gap-04"
        / "raw"
    )
    structured = json.loads(
        (public_run / "_falconest_native_ocr_hybrid_pages.json").read_text(
            encoding="utf-8"
        )
    )
    page = structured["hybrid_pdf_pages"][0]
    image = public_run / "facsimile" / "page-0001.png"
    table = adapter._grid_table_candidate(page["ocr_detections"], image)
    assert table is not None
    assert table["table_detection_method"] == "raster-line-grid"
    assert len(table["table_rows"]) >= 4
    assert len(table["table_rows"][0]) >= 3
    assert table["source_detection_ids"]


def test_rapidocr_raster_grid_candidate_recovers_short_two_row_grid_without_gold() -> None:
    adapter = load_adapter("rapidocr", "3.9.2")
    public_run = (
        ROOT
        / "benchmarks"
        / "runs"
        / "native-ocr-hybrid-public-gap-20260807-v3"
        / "gap-16"
        / "raw"
    )
    structured = json.loads(
        (public_run / "_falconest_native_ocr_hybrid_pages.json").read_text(
            encoding="utf-8"
        )
    )
    page = structured["hybrid_pdf_pages"][0]
    image = public_run / "facsimile" / "page-0001.png"
    # The page contains a compact probability table with only three horizontal
    # rules.  This remains a source-pixel/OCR-geometry test; no GT fields are
    # read by the candidate.
    table = adapter._grid_table_candidate(page["ocr_detections"], image)
    assert table is not None
    assert len(table["table_rows"]) == 2
    assert len(table["table_rows"][0]) == 4
    assert table["table_detection_method"] == "raster-line-grid"
