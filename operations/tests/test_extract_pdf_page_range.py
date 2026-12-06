from __future__ import annotations

from pathlib import Path

import pytest

pypdf = pytest.importorskip("pypdf")
PdfReader = pypdf.PdfReader
PdfWriter = pypdf.PdfWriter

from scripts.extract_pdf_page_range import extract_page_range


def test_extract_page_range_is_inclusive_and_reopens(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    writer = PdfWriter()
    for width in (100, 200, 300, 400):
        writer.add_blank_page(width=width, height=500)
    with source.open("wb") as stream:
        writer.write(stream)

    output = tmp_path / "range.pdf"
    report = extract_page_range(source, output, 2, 4)

    pages = PdfReader(str(output)).pages
    assert report["page_count"] == 3
    assert len(pages) == 3
    assert [float(page.mediabox.width) for page in pages] == [200, 300, 400]


def test_extract_page_range_rejects_out_of_bounds(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with source.open("wb") as stream:
        writer.write(stream)

    with pytest.raises(ValueError, match="source has 1 pages"):
        extract_page_range(source, tmp_path / "range.pdf", 1, 2)
