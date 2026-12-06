from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

INLINE_MATH = re.compile(r"(?<!\\)\$(?!\$)(.+?)(?<!\\)\$")
BLOCK_MATH = re.compile(r"(?ms)^\s*\$\$\s*(.*?)\s*\$\$\s*$")
SLASH_INLINE_MATH = re.compile(r"(?s)\\\((.*?)\\\)")
SLASH_BLOCK_MATH = re.compile(r"(?s)\\\[(.*?)\\\]")


def extract_formulas(markdown: str) -> list[dict[str, Any]]:
    formulas: list[dict[str, Any]] = []
    masked = list(markdown)
    for pattern in (BLOCK_MATH, SLASH_BLOCK_MATH):
        for match in pattern.finditer(markdown):
            formulas.append(
                {
                    "id": f"f{len(formulas) + 1}",
                    "latex": match.group(1).strip(),
                    "display": True,
                    "line": markdown.count("\n", 0, match.start()) + 1,
                }
            )
            for index in range(match.start(), match.end()):
                if masked[index] != "\n":
                    masked[index] = " "
    masked_text = "".join(masked)
    for pattern in (INLINE_MATH, SLASH_INLINE_MATH):
        for match in pattern.finditer(masked_text):
            formulas.append(
                {
                    "id": f"f{len(formulas) + 1}",
                    "latex": match.group(1).strip(),
                    "display": False,
                    "line": markdown.count("\n", 0, match.start()) + 1,
                }
            )
    return formulas


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_object(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _failure_ids(validation: dict[str, Any]) -> set[str]:
    samples = validation.get("samples", {})
    return {
        str(item["id"])
        for group in ("structural_formula_failures", "katex_failures")
        for item in samples.get(group, [])
        if isinstance(item, dict) and item.get("id")
    }


def _find_block(
    document: dict[str, Any], formula: dict[str, Any]
) -> dict[str, Any] | None:
    latex = str(formula.get("latex") or "")
    matches = []
    for block in document.get("blocks", []):
        if not isinstance(block, dict):
            continue
        block_latex = str(block.get("latex") or "")
        markdown = str(block.get("markdown") or "")
        if latex == block_latex or latex in markdown:
            matches.append(block)
    if len(matches) == 1:
        return matches[0]
    display_matches = [
        block
        for block in matches
        if (block.get("type") == "formula") is bool(formula.get("display"))
    ]
    return display_matches[0] if len(display_matches) == 1 else None


def _raw_page_result_path(run_dir: Path, page_number: int) -> Path:
    """Locate Paddle page evidence in direct and composite-adapter layouts."""
    filename = f"source_{page_number - 1}_res.json"
    raw_dir = run_dir / "raw"
    preferred = (
        raw_dir / filename,
        raw_dir / "paddle-scan-specialist" / filename,
        raw_dir / "paddle-formula-specialist" / filename,
    )
    for path in preferred:
        if path.is_file():
            return path
    matches = sorted(raw_dir.rglob(filename)) if raw_dir.is_dir() else []
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise FileNotFoundError(
            f"No Paddle raw page evidence for page {page_number}: {raw_dir}"
        )
    raise RuntimeError(
        "Ambiguous Paddle raw page evidence for page "
        f"{page_number}: {', '.join(str(path) for path in matches)}"
    )


def _raw_page_shape(run_dir: Path, page_number: int) -> tuple[float, float]:
    raw = _read_object(_raw_page_result_path(run_dir, page_number))
    return float(raw["width"]), float(raw["height"])


def _pdf_bbox(
    bbox: list[float],
    *,
    raw_width: float,
    raw_height: float,
    pdf_width: float,
    pdf_height: float,
    padding: float,
) -> tuple[float, float, float, float]:
    x0, top, x1, bottom = bbox
    x_scale = pdf_width / raw_width
    y_scale = pdf_height / raw_height
    return (
        max(0.0, (x0 - padding) * x_scale),
        max(0.0, (top - padding) * y_scale),
        min(pdf_width, (x1 + padding) * x_scale),
        min(pdf_height, (bottom + padding) * y_scale),
    )


def _docling_pdf_bbox(
    bbox: list[float],
    *,
    pdf_width: float,
    pdf_height: float,
    padding: float,
) -> tuple[float, float, float, float]:
    """Convert Docling PDF-point BOTTOMLEFT boxes to raster TOPLEFT boxes."""
    left, bottom, right, top = bbox
    return (
        max(0.0, left - padding),
        max(0.0, pdf_height - top - padding),
        min(pdf_width, right + padding),
        min(pdf_height, pdf_height - bottom + padding),
    )


def _compact_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip().replace(
        "\ufffd", "⟦UNDECODABLE_GLYPH⟧"
    )


def audit(
    run_dir: Path,
    source_pdf: Path,
    output_dir: Path,
    *,
    padding: float = 16.0,
) -> dict[str, Any]:
    import pypdfium2 as pdfium

    document = _read_object(run_dir / "document.json")
    validation = _read_object(run_dir / "validation" / "report.json")
    markdown = (run_dir / "document.md").read_text(
        encoding="utf-8", errors="strict"
    )
    formulas = extract_formulas(markdown)
    failures = [item for item in formulas if item["id"] in _failure_ids(validation)]
    output_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    pdf = pdfium.PdfDocument(str(source_pdf))
    try:
        for formula in failures:
            block = _find_block(document, formula)
            if block is None or not isinstance(block.get("bbox"), list):
                results.append(
                    {
                        **formula,
                        "status": "UNMAPPED",
                        "block_id": None,
                    }
                )
                continue
            page_number = int(block["page"])
            page = pdf[page_number - 1]
            pdf_width, pdf_height = (float(value) for value in page.get_size())
            provenance = block.get("provenance")
            docling_bottomleft = (
                isinstance(provenance, dict)
                and provenance.get("framework") == "docling"
                and provenance.get("coord_origin") == "BOTTOMLEFT"
            )
            if docling_bottomleft:
                raw_width, raw_height = pdf_width, pdf_height
                crop_bbox = _docling_pdf_bbox(
                    [float(value) for value in block["bbox"]],
                    pdf_width=pdf_width,
                    pdf_height=pdf_height,
                    padding=padding,
                )
                coordinate_mapping = "docling-pdf-points-bottomleft-to-raster-topleft"
            else:
                raw_width, raw_height = _raw_page_shape(run_dir, page_number)
                crop_bbox = _pdf_bbox(
                    [float(value) for value in block["bbox"]],
                    raw_width=raw_width,
                    raw_height=raw_height,
                    pdf_width=pdf_width,
                    pdf_height=pdf_height,
                    padding=padding,
                )
                coordinate_mapping = "raw-pixel-topleft-to-pdf-points-topleft"
            object_text = ""
            if docling_bottomleft:
                try:
                    left, bottom, right, top = (
                        float(value) for value in block["bbox"]
                    )
                    text_page = page.get_textpage()
                    object_text = _compact_text(
                        text_page.get_text_bounded(left, bottom, right, top)
                    )
                    text_page.close()
                except Exception:
                    object_text = ""
            crop_name = f"{formula['id']}-p{page_number}-{block['id']}.png"
            scale = 220.0 / 72.0
            bitmap = page.render(scale=scale)
            page_image = bitmap.to_pil()
            left, top, right, bottom = crop_bbox
            crop = page_image.crop(
                (
                    int(left * scale),
                    int(top * scale),
                    max(int(left * scale) + 1, int(right * scale + 0.9999)),
                    max(int(top * scale) + 1, int(bottom * scale + 0.9999)),
                )
            )
            crop.save(output_dir / crop_name)
            bitmap.close()
            page.close()
            results.append(
                {
                    **formula,
                    "status": "MAPPED",
                    "block_id": str(block["id"]),
                    "block_type": str(block.get("type") or ""),
                    "page": page_number,
                    "raw_bbox": block["bbox"],
                    "pdf_bbox": [round(value, 3) for value in crop_bbox],
                    "raw_page_size": [raw_width, raw_height],
                    "pdf_page_size": [pdf_width, pdf_height],
                    "coordinate_mapping": coordinate_mapping,
                    "object_text": object_text,
                    "crop": crop_name,
                    "raw_block_id": block.get("provenance", {}).get(
                        "raw_block_id"
                    ),
                }
            )
    finally:
        pdf.close()

    report = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "created_at": datetime.now(UTC).isoformat(),
        "source_pdf": str(source_pdf.resolve()),
        "source_sha256": _sha256(source_pdf),
        "run_dir": str(run_dir.resolve()),
        "gold_used": False,
        "failure_count": len(failures),
        "mapped_count": sum(item["status"] == "MAPPED" for item in results),
        "undecodable_glyph_markers": sum(
            str(item.get("object_text") or "").count("⟦UNDECODABLE_GLYPH⟧")
            for item in results
        ),
        "items": results,
        "claim_boundary": (
            "Object-layer text and crops are diagnostic evidence, not formula Gold. "
            "A human must adjudicate exact mathematical structure before scoring."
        ),
    }
    _write_object(output_dir / "formula-failure-region-audit.json", report)
    return report


def main() -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="strict")
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--source-pdf", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--padding", type=float, default=16.0)
    args = parser.parse_args()
    report = audit(
        args.run_dir.resolve(),
        args.source_pdf.resolve(),
        args.output_dir.resolve(),
        padding=args.padding,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
