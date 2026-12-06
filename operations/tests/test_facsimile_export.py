from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import pypdfium2

from pipeline.export.unified import render_document_outputs
from pipeline.protocol import validate_document, validate_html
from scripts.render_unified_run import _extract_page_facsimiles


ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _document(source_sha256: str) -> dict:
    return {
        "schema_version": "3.0.1",
        "run_id": "facsimile-test",
        "source": {
            "file_name": "sample.pdf",
            "sha256": source_sha256,
            "page_count": 1,
        },
        "recognition": {
            "framework": "test",
            "version": "1",
            "mode": "offline",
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
                "bbox": None,
                "text": "Editable transcript",
                "markdown": "Editable transcript",
                "provenance": {
                    "framework": "test",
                    "framework_version": "1",
                    "mode": "offline",
                    "page": 1,
                },
            }
        ],
    }


def test_html_embeds_facsimile_separately_from_semantic_transcript(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "facsimile.png"
    asset.write_bytes(ONE_PIXEL_PNG)
    document = _document("a" * 64)
    document["facsimile"] = {
        "kind": "source-pdf-page-raster",
        "dpi": 144,
        "semantic_score_affected": False,
        "pages": [
            {
                "page": 1,
                "source_asset": "facsimile.png",
                "png_sha256": hashlib.sha256(ONE_PIXEL_PNG).hexdigest(),
                "pixel_width": 1,
                "pixel_height": 1,
            }
        ],
    }
    validate_document(document)

    output = tmp_path / "output"
    output.mkdir()
    render_document_outputs(document, output, tmp_path)

    html_value = (output / "document.html").read_text(encoding="utf-8")
    validate_html(document, html_value)
    assert 'class="facsimile-view"' in html_value
    assert 'data-facsimile-page="1"' in html_value
    assert "data:image/png;base64," in html_value
    assert "它不计入下方可编辑文本、公式与表格的识别得分" in html_value
    assert 'class="semantic-transcript"' in html_value
    assert html_value.count('class="block-copy"') == 1


def test_extract_page_facsimile_records_source_and_pixel_hashes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.pdf"
    pdf = pypdfium2.PdfDocument.new()
    page = pdf.new_page(width=72, height=144)
    page.close()
    pdf.save(source)
    pdf.close()
    document = _document(hashlib.sha256(source.read_bytes()).hexdigest())

    counts = _extract_page_facsimiles(
        document,
        source,
        tmp_path / "richtext",
        tmp_path,
        dpi=72,
    )

    assert counts == {
        "expected_facsimile_pages": 1,
        "rendered_facsimile_pages": 1,
        "missing_facsimile_pages": 0,
    }
    facsimile = document["facsimile"]
    assert facsimile["source_hash_verified"] is True
    assert facsimile["semantic_score_affected"] is False
    assert facsimile["page_count"] == 1
    page = facsimile["pages"][0]
    rendered = tmp_path / page["source_asset"]
    assert rendered.is_file()
    assert page["png_sha256"] == hashlib.sha256(rendered.read_bytes()).hexdigest()
    assert page["pixel_width"] == 72
    assert page["pixel_height"] == 144
