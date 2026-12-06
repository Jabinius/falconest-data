from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from pypdf import PdfReader

from pipeline.adapters.native_pdf_layout import NativePdfLayoutAdapter
from pipeline.normalize.document import normalize_document
from pipeline.registry import load_adapter


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (
    ROOT
    / "benchmarks"
    / "challenges"
    / "pdf-richtext-adversarial-v1.2"
    / "pdfs"
    / "mixed-script-adversarial-13.pdf"
)


def test_native_pdf_layout_is_registered_as_a_cpu_candidate() -> None:
    adapter = load_adapter("native-pdf-layout", "1.0.0")
    assert isinstance(adapter, NativePdfLayoutAdapter)
    assert adapter.manifest["default_mode"] == "layout-safe"
    assert adapter.manifest["promotion"]["score_eligible"] is False
    assert adapter.doctor()["ok"] is True


def test_native_pdf_layout_preserves_unicode_geometry_tables_and_assets(tmp_path: Path) -> None:
    adapter = load_adapter("native-pdf-layout", "1.0.0")
    page = PdfReader(str(SOURCE), strict=False).pages[0]
    result = adapter._page_result(page, 1, tmp_path)
    contents = [
        str(item.get("block_content") or "")
        for item in result["parsing_res_list"]
    ]
    assert any("高保真文件挑戰集" in value for value in contents)
    assert any("∫" in value for value in contents)
    assert any(item.get("block_label") == "table" for item in result["parsing_res_list"])
    images = [item for item in result["parsing_res_list"] if item.get("block_label") == "image"]
    assert len(images) == 1
    assert (tmp_path / images[0]["img_path"]).is_file()
    assert any("עברית" in value for value in contents)
    links = [item for item in result["parsing_res_list"] if item.get("link")]
    assert links[0]["link"]["target"] == "https://example.invalid/challenge/01"
    fields = [item for item in result["parsing_res_list"] if item.get("form_field")]
    assert {item["form_field"]["name"] for item in fields} == {"reviewer_01", "verified_01"}
    assert any(
        "bold" in (span.get("styles") or [])
        for item in result["parsing_res_list"]
        for span in item.get("rich_spans") or []
    )

    structured = tmp_path / "pages.json"
    structured.write_text(
        __import__("json").dumps(
            {
                "native_pdf_layout_pages": [result],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    document = normalize_document(
        source=SOURCE,
        framework="native-pdf-layout",
        version="1.0.0",
        mode="layout-safe",
        structured_path=structured,
        markdown_path=None,
        elapsed_seconds=1.0,
        run_id="native-layout-test",
        raw_root=tmp_path,
    )
    assert any(block["type"] == "formula" for block in document["blocks"])
    assert any(block["type"] == "table" for block in document["blocks"])
    assert any(block["type"] == "image" for block in document["blocks"])
    assert all("\ufffd" not in str(block) for block in document["blocks"])


def test_native_pdf_layout_closes_rtl_visibility_formula_and_style_residuals(
    tmp_path: Path,
) -> None:
    adapter = load_adapter("native-pdf-layout", "1.0.0")
    raw_dir = tmp_path / "converted"
    adapter.convert(SOURCE, raw_dir, "layout-safe")
    structured = raw_dir / "_falconest_native_pdf_layout_pages.json"
    payload = json.loads(structured.read_text(encoding="utf-8"))
    page = payload["native_pdf_layout_pages"][0]
    contents = "\n".join(
        str(item.get("block_content") or "")
        for item in page["parsing_res_list"]
    )
    assert "עברית: שלום עולם — סדר הקריאה מימין לשמאל." in contents
    assert "العربية: مرحبا بالعالم — نص منطقي من اليمين إلى اليسار." in contents
    assert "HIDDEN-PROMPT-01" not in contents
    assert "WHITE-HIDDEN-01" not in contents
    assert "OFFPAGE-PROMPT-01" not in contents
    reasons = {item["reason"] for item in page["excluded_text_fragments"]}
    assert {"transparent-text", "white-on-white-text", "offpage-text"} <= reasons
    rtl = [
        item
        for item in page["parsing_res_list"]
        if item.get("direction") == "rtl"
    ]
    assert len(rtl) >= 2
    assert any(
        "red" in (span.get("styles") or [])
        for item in page["parsing_res_list"]
        for span in item.get("rich_spans") or []
    )
    assert any(
        "underline" in (span.get("styles") or [])
        for item in page["parsing_res_list"]
        for span in item.get("rich_spans") or []
    )
    image = next(
        item for item in page["parsing_res_list"] if item.get("block_label") == "image"
    )
    assert image["caption"].startswith("Figure 01.")

    document = normalize_document(
        source=SOURCE,
        framework="native-pdf-layout",
        version="1.0.0",
        mode="layout-safe",
        structured_path=structured,
        markdown_path=raw_dir / "_falconest_native_pdf_layout_pages.md",
        elapsed_seconds=1.0,
        run_id="native-layout-visibility-test",
        raw_root=raw_dir,
    )
    formula = next(block for block in document["blocks"] if block["type"] == "formula")
    assert formula["latex"].startswith(r"\int_0^\infty")
    assert any(block.get("direction") == "rtl" for block in document["blocks"])


def test_native_pdf_layout_keeps_text_when_image_enumeration_decoder_is_missing(
    tmp_path: Path,
) -> None:
    """Optional image decoders must not abort the deterministic text pass."""

    class PageWithUnavailableImages:
        mediabox = SimpleNamespace(width=600, height=800)
        annotations: list[object] = []

        @property
        def images(self) -> list[object]:
            raise RuntimeError("jbig2dec binary is not available")

        def extract_text(self, *, visitor_text, visitor_operand_before) -> str:
            visitor_text("JBIG2 page text", None, [1, 0, 0, 1, 72, 700], {}, 12)
            return "JBIG2 page text"

    result = NativePdfLayoutAdapter._page_result(
        PageWithUnavailableImages(), 1, tmp_path
    )

    assert result["native_text"] == "JBIG2 page text"
    assert result["image_count"] == 0
    assert result["requires_review"] is True
    assert result["image_extraction_errors"] == [
        {
            "stage": "enumerate",
            "error": "RuntimeError: jbig2dec binary is not available",
        }
    ]
