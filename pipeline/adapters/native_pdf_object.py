from __future__ import annotations

import json
import hashlib
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


def _facsimile_records(raw_dir: Path, files: list[Path]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for output in sorted(files, key=lambda item: item.name):
        if not output.is_file():
            continue
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        try:
            relative = output.relative_to(raw_dir).as_posix()
        except ValueError:
            relative = output.name
        records.append(
            {
                "page": len(records) + 1,
                "source_asset": relative,
                "png_sha256": digest,
            }
        )
    return records


def _render_pdfium_facsimile(source: Path, raw_dir: Path) -> dict[str, Any]:
    import pypdfium2

    facsimile_root = raw_dir / "facsimile"
    facsimile_root.mkdir(parents=True, exist_ok=True)
    facsimile_pages: list[dict[str, Any]] = []
    pdfium_document = pypdfium2.PdfDocument(str(source))
    try:
        for page_index in range(len(pdfium_document)):
            page = pdfium_document[page_index]
            try:
                image = page.render(scale=2.0, may_draw_forms=True).to_pil()
                output = facsimile_root / f"page-{page_index + 1:04d}.png"
                image.save(output, format="PNG")
                digest = hashlib.sha256(output.read_bytes()).hexdigest()
                facsimile_pages.append(
                    {
                        "page": page_index + 1,
                        "source_asset": output.relative_to(raw_dir).as_posix(),
                        "png_sha256": digest,
                    }
                )
            finally:
                page.close()
    finally:
        pdfium_document.close()
    return {
        "renderer": "PDFium",
        "renderer_version": str(pypdfium2.PYPDFIUM_INFO.version),
        "dpi": 144,
        "pages": facsimile_pages,
        "status": "COMPLETED",
        "claim_boundary": (
            "Fixed-renderer page appearance only; it is not editable semantics "
            "or cross-renderer pixel equivalence."
        ),
    }


def _render_poppler_facsimile(
    source: Path,
    raw_dir: Path,
    *,
    pdfium_error: str,
) -> dict[str, Any]:
    from pipeline.poppler import default_pdftoppm

    executable = default_pdftoppm()
    if executable is None or not executable.is_file():
        raise RuntimeError("Poppler pdftoppm is unavailable")
    facsimile_root = raw_dir / "facsimile"
    facsimile_root.mkdir(parents=True, exist_ok=True)
    prefix = facsimile_root / "_poppler-page"
    for stale in facsimile_root.glob("_poppler-page-*.png"):
        stale.unlink(missing_ok=True)
    command = [
        str(executable),
        "-png",
        "-r",
        "144",
        str(source),
        str(prefix),
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=1800,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-2000:]
        raise RuntimeError(
            f"pdftoppm exited {completed.returncode}: {detail}"
        )
    rendered = sorted(
        facsimile_root.glob("_poppler-page-*.png"),
        key=lambda item: int(item.stem.rsplit("-", 1)[-1]),
    )
    if not rendered:
        raise RuntimeError("pdftoppm produced no PNG pages")
    final_files: list[Path] = []
    for page_number, temporary in enumerate(rendered, 1):
        target = facsimile_root / f"page-{page_number:04d}.png"
        temporary.replace(target)
        final_files.append(target)
    return {
        "renderer": "Poppler",
        "renderer_version": "pdftoppm",
        "dpi": 144,
        "pages": _facsimile_records(raw_dir, final_files),
        "status": "COMPLETED_FALLBACK",
        "fallback_from": "PDFium",
        "fallback_reason": pdfium_error,
        "command": command,
        "claim_boundary": (
            "Poppler fallback preserves page pixels as source evidence when "
            "PDFium cannot decode the input; it is not editable semantics or "
            "cross-renderer pixel equivalence."
        ),
    }


def render_pdf_facsimile(source: Path, raw_dir: Path) -> dict[str, Any]:
    try:
        return _render_pdfium_facsimile(source, raw_dir)
    except Exception as pdfium_exc:
        pdfium_error = f"{type(pdfium_exc).__name__}: {pdfium_exc}"
        try:
            return _render_poppler_facsimile(
                source,
                raw_dir,
                pdfium_error=pdfium_error,
            )
        except Exception as poppler_exc:
            return {
                "renderer": "unavailable",
                "renderer_version": None,
                "dpi": 144,
                "pages": [],
                "status": "NEEDS_REVIEW",
                "pdfium_error": pdfium_error,
                "poppler_error": f"{type(poppler_exc).__name__}: {poppler_exc}",
                "claim_boundary": (
                    "No local page renderer could decode the PDF. Semantic "
                    "transcription is not score-eligible and requires review."
                ),
            }


class NativePdfObjectAdapter(FrameworkAdapter):
    """Deterministic born-digital fallback based on portable PDF libraries."""

    def doctor(self) -> dict[str, Any]:
        missing: list[str] = []
        versions: dict[str, str] = {}
        try:
            import pypdf

            versions["pypdf"] = str(pypdf.__version__)
        except ImportError:
            missing.append("pypdf")
        try:
            import pypdfium2

            versions["pypdfium2"] = str(pypdfium2.PYPDFIUM_INFO.version)
        except ImportError:
            missing.append("pypdfium2")
        return {
            "framework": "native-pdf-object",
            "version": self.version,
            "ok": not missing,
            "offline": True,
            "missing": missing,
            "libraries": versions,
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest["modes"]:
            raise ValueError(f"Unsupported native PDF mode: {mode}")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(f"Native PDF doctor failed: {health['missing']}")
        if source.suffix.casefold() != ".pdf":
            raise ValueError("native-pdf-object only accepts PDF input")

        from pypdf import PdfReader
        raw_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        reader = PdfReader(str(source), strict=False)
        blocks: list[dict[str, Any]] = []
        page_diagnostics: list[dict[str, Any]] = []
        markdown_pages: list[str] = []
        for page_number, page in enumerate(reader.pages, 1):
            error = ""
            try:
                text = page.extract_text(extraction_mode="layout") or ""
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                try:
                    text = page.extract_text() or ""
                except Exception as fallback_exc:
                    text = ""
                    error += f"; fallback={type(fallback_exc).__name__}: {fallback_exc}"
            replacement_characters = text.count("\ufffd")
            text = re.sub(
                "\ufffd+",
                lambda match: f"⟦UNDECODABLE_GLYPH×{len(match.group(0))}⟧",
                text,
            )
            text = text.replace("\x00", "").strip()
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            if text:
                blocks.append(
                    {
                        "type": "paragraph",
                        "text": text,
                        "prov": [
                            {
                                "page_no": page_number,
                                "bbox": [0.0, 0.0, width, height],
                            }
                        ],
                        "requires_review": replacement_characters > 0,
                        "recognition_warnings": (
                            [
                                {
                                    "kind": "undecodable-glyph",
                                    "count": replacement_characters,
                                }
                            ]
                            if replacement_characters
                            else []
                        ),
                    }
                )
                markdown_pages.append(text)
            page_diagnostics.append(
                {
                    "page": page_number,
                    "characters": len(text),
                    "requires_ocr": not bool(text),
                    "undecodable_glyphs": replacement_characters,
                    "requires_review": not bool(text) or replacement_characters > 0,
                    "error": error,
                }
            )

        facsimile = render_pdf_facsimile(source, raw_dir)

        elapsed = time.monotonic() - started
        structured_path = raw_dir / "native-pdf-object.json"
        markdown_path = raw_dir / "native-pdf-object.md"
        structured_path.write_text(
            json.dumps(
                {
                    "schema_version": "native-pdf-object-raw-v1",
                    "blocks": blocks,
                    "pages": page_diagnostics,
                    "facsimile": facsimile,
                    "claim_boundary": (
                        "Born-digital text fallback only; empty pages require OCR and page-level "
                        "layout is not inferred from the one-block-per-page representation."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        markdown_path.write_text(
            "\n\n---\n\n".join(markdown_pages).rstrip() + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=markdown_path,
            structured_path=structured_path,
            elapsed_seconds=elapsed,
            command=["python-library", "pypdf", "pypdfium2"],
        )
