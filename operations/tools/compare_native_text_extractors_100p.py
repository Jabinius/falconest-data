from __future__ import annotations

import json
from pathlib import Path

import pypdfium2
from pypdf import PdfReader


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT_ROOT / "benchmarks" / "cases" / "linear-algebra-strang-100p" / "source.pdf"
REPORT = PROJECT_ROOT / "benchmarks" / "reports" / "native-text-extractor-unicode-100p-20260804.json"


def main() -> int:
    pypdf_reader = PdfReader(str(SOURCE), strict=False)
    pdfium_reader = pypdfium2.PdfDocument(str(SOURCE))
    pages: list[dict[str, object]] = []
    try:
        for page_index, pypdf_page in enumerate(pypdf_reader.pages):
            try:
                pypdf_text = pypdf_page.extract_text(extraction_mode="layout") or ""
            except Exception:
                pypdf_text = pypdf_page.extract_text() or ""
            pdfium_page = pdfium_reader[page_index]
            try:
                text_page = pdfium_page.get_textpage()
                try:
                    pdfium_text = text_page.get_text_range() or ""
                finally:
                    text_page.close()
            finally:
                pdfium_page.close()
            pages.append(
                {
                    "page": page_index + 1,
                    "pypdf_characters": len(pypdf_text),
                    "pypdf_replacement_characters": pypdf_text.count("\ufffd"),
                    "pdfium_characters": len(pdfium_text),
                    "pdfium_replacement_characters": pdfium_text.count("\ufffd"),
                    "pypdf_nul_characters": pypdf_text.count("\x00"),
                    "pdfium_nul_characters": pdfium_text.count("\x00"),
                }
            )
    finally:
        pdfium_reader.close()
    summary = {
        "pages": len(pages),
        "pypdf_characters": sum(int(item["pypdf_characters"]) for item in pages),
        "pypdf_replacement_characters": sum(
            int(item["pypdf_replacement_characters"]) for item in pages
        ),
        "pdfium_characters": sum(int(item["pdfium_characters"]) for item in pages),
        "pdfium_replacement_characters": sum(
            int(item["pdfium_replacement_characters"]) for item in pages
        ),
        "pages_where_pdfium_reduces_replacements": sum(
            int(item["pdfium_replacement_characters"])
            < int(item["pypdf_replacement_characters"])
            for item in pages
        ),
    }
    report = {
        "schema_version": "native-text-extractor-unicode-comparison-v1",
        "status": "DIAGNOSTIC_NOT_SEMANTIC_SCORE",
        "summary": summary,
        "pages": pages,
        "claim_boundary": (
            "Replacement-character counts identify decoding defects only. Fewer replacements "
            "do not establish correct glyph identity, reading order or semantic accuracy."
        ),
    }
    REPORT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
