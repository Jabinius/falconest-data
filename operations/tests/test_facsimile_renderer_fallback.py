from __future__ import annotations

from pathlib import Path

from pipeline.adapters import native_pdf_object


def test_facsimile_renderer_uses_poppler_after_pdfium_failure(
    monkeypatch, tmp_path: Path
) -> None:
    def fail_pdfium(source: Path, raw_dir: Path) -> dict:
        raise RuntimeError("jbig2dec binary is not available")

    def poppler(source: Path, raw_dir: Path, *, pdfium_error: str) -> dict:
        return {
            "renderer": "Poppler",
            "status": "COMPLETED_FALLBACK",
            "fallback_from": "PDFium",
            "fallback_reason": pdfium_error,
            "pages": [{"page": 1}],
        }

    monkeypatch.setattr(native_pdf_object, "_render_pdfium_facsimile", fail_pdfium)
    monkeypatch.setattr(native_pdf_object, "_render_poppler_facsimile", poppler)

    result = native_pdf_object.render_pdf_facsimile(
        tmp_path / "source.pdf", tmp_path / "raw"
    )

    assert result["renderer"] == "Poppler"
    assert result["status"] == "COMPLETED_FALLBACK"
    assert "jbig2dec" in result["fallback_reason"]


def test_facsimile_renderer_fails_closed_when_both_backends_fail(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        native_pdf_object,
        "_render_pdfium_facsimile",
        lambda source, raw_dir: (_ for _ in ()).throw(
            RuntimeError("pdfium failed")
        ),
    )
    monkeypatch.setattr(
        native_pdf_object,
        "_render_poppler_facsimile",
        lambda source, raw_dir, *, pdfium_error: (_ for _ in ()).throw(
            RuntimeError("poppler failed")
        ),
    )

    result = native_pdf_object.render_pdf_facsimile(
        tmp_path / "source.pdf", tmp_path / "raw"
    )

    assert result["status"] == "NEEDS_REVIEW"
    assert result["pages"] == []
    assert "pdfium failed" in result["pdfium_error"]
    assert "poppler failed" in result["poppler_error"]
