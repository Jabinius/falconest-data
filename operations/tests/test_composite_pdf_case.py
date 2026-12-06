import json
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from scripts.build_composite_pdf_case import build


def _pdf(path: Path, pages: int) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=200)
    with path.open("wb") as stream:
        writer.write(stream)


def test_composite_case_preserves_page_map_and_refuses_holdout(tmp_path: Path, monkeypatch) -> None:
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    _pdf(first, 3)
    _pdf(second, 2)
    spec = tmp_path / "spec.json"
    spec.write_text(
        json.dumps(
            {
                "case_id": "test",
                "expected_pages": 3,
                "holdout": False,
                "gold_used": False,
                "parts": [
                    {"label": "a", "path": "first.pdf", "page_start": 2, "page_end": 3},
                    {"label": "b", "path": "second.pdf", "page_start": 1, "page_end": 1},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("scripts.build_composite_pdf_case.ROOT", tmp_path)
    result = build(spec, tmp_path / "output")
    assert result["page_count"] == 3
    assert [item["source_page"] for item in result["page_map"]] == [2, 3, 1]
    assert len(PdfReader(str(tmp_path / "output" / "source.pdf")).pages) == 3
    assert result["holdout"] is False
    assert result["score_eligible"] is False
