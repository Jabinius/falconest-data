from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import render_document_outputs
from pipeline.protocol import validate_document, validate_html
from pipeline.routing.confidence import annotate_document_routes


def _strict_json(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise ValueError(f"NUL byte in {path}")
    text = raw.decode("utf-8", errors="strict")
    if "\ufffd" in text:
        raise ValueError(f"replacement character in {path}")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise TypeError(f"document root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _experiment_sources(experiment_path: Path | None) -> dict[str, Path]:
    if experiment_path is None:
        return {}
    experiment = _strict_json(experiment_path)
    sources: dict[str, Path] = {}
    for record in experiment.get("records", []):
        if not isinstance(record, dict) or record.get("status") != "COMPLETED":
            continue
        document_id = str(record.get("id") or "")
        source = record.get("source")
        if document_id and isinstance(source, str) and source:
            sources[document_id] = Path(source).resolve()
    return sources


def _extract_image_regions(
    document: dict[str, Any],
    source_pdf: Path | None,
    destination: Path,
    raw_root: Path,
    *,
    dpi: float,
) -> dict[str, int]:
    image_blocks = [
        block for block in document["blocks"] if block.get("type") == "image"
    ]
    counts = {
        "image_blocks": len(image_blocks),
        "extracted_images": 0,
        "image_placeholders": len(image_blocks),
    }
    if not image_blocks or source_pdf is None or not source_pdf.is_file():
        return counts
    if _sha256(source_pdf) != str(document["source"]["sha256"]):
        raise ValueError(f"source PDF hash mismatch: {source_pdf}")

    import pypdfium2

    extracted_dir = destination / "assets" / "extracted"
    extracted_dir.mkdir(parents=True, exist_ok=True)
    pdf = pypdfium2.PdfDocument(str(source_pdf))
    try:
        for block in image_blocks:
            bbox = block.get("bbox")
            page_number = int(block.get("page") or 0)
            if (
                not isinstance(bbox, list)
                or len(bbox) != 4
                or page_number < 1
                or page_number > len(pdf)
            ):
                continue
            normalized = [float(value) for value in bbox]
            x0, y0, x1, y1 = normalized
            if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
                continue

            page = pdf[page_number - 1]
            try:
                width, height = page.get_size()
                crop = (
                    width * x0 / 1000.0,
                    height * (1000.0 - y1) / 1000.0,
                    width * (1000.0 - x1) / 1000.0,
                    height * y0 / 1000.0,
                )
                bitmap = page.render(
                    scale=dpi / 72.0,
                    crop=crop,
                    draw_annots=True,
                    rev_byteorder=True,
                )
                try:
                    asset_ref = str(block["image"]["asset_ref"])
                    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", asset_ref)
                    output_path = extracted_dir / f"{safe_name}.png"
                    bitmap.to_pil().save(output_path, format="PNG")
                finally:
                    bitmap.close()
            finally:
                page.close()

            provenance = block.setdefault("provenance", {})
            provenance["source_asset"] = output_path.resolve().relative_to(
                raw_root.resolve()
            ).as_posix()
            provenance["asset_extraction"] = {
                "kind": "page-region-crop",
                "dpi": dpi,
                "source_pdf_sha256": document["source"]["sha256"],
                "bbox_coordinate_space": "normalized-1000",
                "bbox": normalized,
            }
            counts["extracted_images"] += 1
    finally:
        pdf.close()
    counts["image_placeholders"] -= counts["extracted_images"]
    return counts


def _extract_page_facsimiles(
    document: dict[str, Any],
    source_pdf: Path | None,
    destination: Path,
    raw_root: Path,
    *,
    dpi: float,
) -> dict[str, int]:
    expected_pages = int(document["source"]["page_count"])
    counts = {
        "expected_facsimile_pages": expected_pages,
        "rendered_facsimile_pages": 0,
        "missing_facsimile_pages": expected_pages,
    }
    if source_pdf is None or not source_pdf.is_file():
        return counts
    if _sha256(source_pdf) != str(document["source"]["sha256"]):
        raise ValueError(f"source PDF hash mismatch: {source_pdf}")

    import pypdfium2

    extracted_dir = destination / "assets" / "facsimile"
    extracted_dir.mkdir(parents=True, exist_ok=True)
    pdf = pypdfium2.PdfDocument(str(source_pdf))
    try:
        if len(pdf) != expected_pages:
            raise ValueError(
                "source PDF page-count mismatch: "
                f"document={expected_pages}, pdf={len(pdf)}"
            )
        pages: list[dict[str, Any]] = []
        for page_index in range(len(pdf)):
            page = pdf[page_index]
            try:
                bitmap = page.render(
                    scale=dpi / 72.0,
                    draw_annots=True,
                    rev_byteorder=True,
                )
                try:
                    output_path = (
                        extracted_dir / f"page-{page_index + 1:04d}.png"
                    )
                    image = bitmap.to_pil()
                    image.save(output_path, format="PNG")
                    pixel_width, pixel_height = image.size
                finally:
                    bitmap.close()
            finally:
                page.close()
            pages.append(
                {
                    "page": page_index + 1,
                    "source_asset": output_path.resolve().relative_to(
                        raw_root.resolve()
                    ).as_posix(),
                    "png_sha256": _sha256(output_path),
                    "pixel_width": int(pixel_width),
                    "pixel_height": int(pixel_height),
                }
            )
    finally:
        pdf.close()

    document["facsimile"] = {
        "kind": "source-pdf-page-raster",
        "renderer": "pypdfium2/pdfium",
        "dpi": dpi,
        "source_pdf_sha256": document["source"]["sha256"],
        "source_hash_verified": True,
        "semantic_score_affected": False,
        "page_count": len(pages),
        "pages": pages,
    }
    counts["rendered_facsimile_pages"] = len(pages)
    counts["missing_facsimile_pages"] = expected_pages - len(pages)
    return counts


def render_run(
    documents_root: Path,
    output_root: Path,
    raw_root: Path,
    *,
    experiment_path: Path | None = None,
    image_dpi: float = 144.0,
    facsimile_dpi: float = 144.0,
) -> dict[str, Any]:
    document_paths = sorted(documents_root.glob("*/document.json"))
    if not document_paths:
        raise FileNotFoundError(f"no */document.json files below {documents_root}")

    source_by_document = _experiment_sources(experiment_path)
    records: list[dict[str, Any]] = []
    for document_path in document_paths:
        document = _strict_json(document_path)
        validate_document(document)
        annotate_document_routes(document)

        document_id = document_path.parent.name
        destination = output_root / document_id
        destination.mkdir(parents=True, exist_ok=True)
        facsimile_counts = _extract_page_facsimiles(
            document,
            source_by_document.get(document_id),
            destination,
            raw_root,
            dpi=facsimile_dpi,
        )
        asset_counts = _extract_image_regions(
            document,
            source_by_document.get(document_id),
            destination,
            raw_root,
            dpi=image_dpi,
        )
        render_document_outputs(document, destination, raw_root)
        (destination / "document.json").write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        html_path = destination / "document.html"
        html_text = html_path.read_bytes().decode("utf-8", errors="strict")
        if "\ufffd" in html_text or "\x00" in html_text:
            raise ValueError(f"invalid Unicode sentinel in {html_path}")
        validate_html(document, html_text)

        visible_blocks = [
            block for block in document["blocks"] if not block.get("suppressed")
        ]
        records.append(
            {
                "document_id": document_id,
                "source_file": document["source"]["file_name"],
                "block_count": len(document["blocks"]),
                "visible_block_count": len(visible_blocks),
                "copy_control_count": html_text.count('class="block-copy"'),
                **asset_counts,
                **facsimile_counts,
                "requires_review": bool(
                    document.get("routing", {}).get("review_block_count")
                ),
                "routing": document.get("routing", {}),
                "formats": ["html", "markdown", "text", "document-json"],
                "status": "VALIDATED",
            }
        )

    manifest = {
        "schema_version": "1.0",
        "documents_root": str(documents_root.resolve()),
        "raw_root": str(raw_root.resolve()),
        "document_count": len(records),
        "strict_utf8": True,
        "offline_html": True,
        "segmented_copy": True,
        "routing_policy": {
            "versions": sorted(
                {
                    str(record.get("routing", {}).get("policy_version") or "")
                    for record in records
                }
            ),
            "semantic_candidate_replacements": sum(
                int(
                    record.get("routing", {}).get(
                        "semantic_candidate_replacements"
                    )
                    or 0
                )
                for record in records
            ),
            "review_blocks": sum(
                int(record.get("routing", {}).get("review_block_count") or 0)
                for record in records
            ),
            "claim_boundary": (
                "Routing metadata does not establish semantic accuracy or "
                "authorize promotion."
            ),
        },
        "facsimile": {
            "method": "PDFium full-page raster",
            "dpi": facsimile_dpi,
            "source_hash_verified": True,
            "pixel_hash_recorded": True,
            "semantic_score_affected": False,
            "expected_pages": sum(
                record["expected_facsimile_pages"] for record in records
            ),
            "rendered_pages": sum(
                record["rendered_facsimile_pages"] for record in records
            ),
            "missing_pages": sum(
                record["missing_facsimile_pages"] for record in records
            ),
        },
        "image_extraction": {
            "method": "PDF page-region crop",
            "dpi": image_dpi,
            "source_hash_verified": True,
            "image_blocks": sum(record["image_blocks"] for record in records),
            "extracted_images": sum(
                record["extracted_images"] for record in records
            ),
            "image_placeholders": sum(
                record["image_placeholders"] for record in records
            ),
        },
        "records": records,
    }
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render and validate unified document JSON as offline rich text."
    )
    parser.add_argument("--documents-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument(
        "--experiment",
        type=Path,
        help="Optional experiment.json mapping document IDs to source PDFs.",
    )
    parser.add_argument("--image-dpi", type=float, default=144.0)
    parser.add_argument("--facsimile-dpi", type=float, default=144.0)
    args = parser.parse_args()

    manifest = render_run(
        args.documents_root.resolve(),
        args.output_root.resolve(),
        args.raw_root.resolve(),
        experiment_path=(
            args.experiment.resolve() if args.experiment is not None else None
        ),
        image_dpi=args.image_dpi,
        facsimile_dpi=args.facsimile_dpi,
    )
    print(
        json.dumps(
            {
                "document_count": manifest["document_count"],
                "strict_utf8": manifest["strict_utf8"],
                "offline_html": manifest["offline_html"],
                "segmented_copy": manifest["segmented_copy"],
                "facsimile": manifest["facsimile"],
                "image_extraction": manifest["image_extraction"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
