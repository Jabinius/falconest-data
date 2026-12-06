from __future__ import annotations

from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from pipeline.export.docx_export import render_document_docx


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def test_docx_preserves_mixed_content_and_explicit_review_boundary(tmp_path: Path) -> None:
    image = tmp_path / "figure.png"
    image.write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010806000000" 
            "1f15c4890000000d49444154789c6360f8cfc000000301010018dd8db4" 
            "0000000049454e44ae426082"
        )
    )
    document = {
        "schema_version": "3.0.1",
        "source": {"sha256": "a" * 64},
        "blocks": [
            {"id": "p1-b1", "type": "heading", "level": 1, "text": "混合文档"},
            {
                "id": "p1-b2",
                "type": "paragraph",
                "rich_spans": [
                    {"text": "加粗", "styles": ["bold"]},
                    {"text": "与普通文本", "styles": []},
                ],
                "requires_review": True,
            },
            {"id": "f1", "type": "formula", "latex": r"\\frac{a+b}{c}"},
            {
                "id": "p1-b3",
                "type": "image",
                "provenance": {"source_asset": image.name},
                "image": {"alt": "原始图", "caption": "图 1"},
            },
            {
                "id": "p1-b5",
                "type": "image",
                "provenance": {"source_asset": "missing-source.png"},
                "image": {"alt": "缺失图像"},
            },
            {
                "id": "p1-b4",
                "type": "table",
                "caption": "表 1",
                "table": {
                    "cells": [["列 A", "列 B"], ["1", "2"]],
                    "spans": [{"row": 0, "column": 0, "column_span": 2, "text": "合并表头"}],
                },
            },
        ],
    }

    output = render_document_docx(document, tmp_path / "document.docx", tmp_path)
    assert output.is_file()
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert "word/document.xml" in names
        assert "word/styles.xml" in names
        assert "word/numbering.xml" in names
        assert "word/media/image1.png" in names
        document_xml = archive.read("word/document.xml")
        rels_xml = archive.read("word/_rels/document.xml.rels")
        custom_xml = archive.read("docProps/custom.xml")

    assert b"\xef\xbf\xbd" not in document_xml
    root = ET.fromstring(document_xml)
    text = "".join(root.itertext())
    assert "混合文档" in text
    assert "\\\\frac{a+b}{c}" in text
    assert "[FALCONEST_BLOCK_ID:p1-b1]" in text
    assert "[FALCONEST_BLOCK_ID:f1]" in text
    assert "[FALCONEST_BLOCK_ID:p1-b5]" in text
    assert "[FALCONEST_IMAGE_ASSET_UNAVAILABLE]" in text
    assert "[FALCONEST_REVIEW_REQUIRED]" in text
    assert root.find(f".//{{{W}}}gridSpan") is not None
    table_width = root.find(f".//{{{W}}}tblW")
    assert table_width is not None
    assert table_width.attrib.get("w") == "9360"
    assert root.find(f".//{{{W}}}vanish") is not None
    relationships = ET.fromstring(rels_xml)
    assert any(item.attrib.get("Target") == "media/image1.png" for item in relationships)
    assert b"falconest_claim_boundary" in custom_xml


def test_docx_emits_vertical_merge_continuations(tmp_path: Path) -> None:
    document = {
        "schema_version": "3.0.1",
        "source": {"sha256": "b" * 64},
        "blocks": [
            {
                "id": "p1-b1",
                "type": "table",
                "table": {
                    "cells": [["A", "B"], ["x", "merged"], ["y", ""]],
                    "spans": [
                        {"row": 0, "column": 0, "column_span": 2, "text": "AB"},
                        {"row": 1, "column": 1, "row_span": 2, "text": "merged"},
                    ],
                },
            }
        ],
    }
    output = render_document_docx(document, tmp_path / "vertical-merge.docx", tmp_path)
    with ZipFile(output) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    assert root.find(f'.//{{{W}}}vMerge[@val="restart"]') is not None
    assert root.find(f'.//{{{W}}}vMerge[@val="continue"]') is not None
