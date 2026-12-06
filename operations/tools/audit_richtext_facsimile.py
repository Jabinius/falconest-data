from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.protocol import validate_document, validate_html


REMOTE_REFERENCE = re.compile(
    r"""(?:src|href)=["'](?!data:|#)(?:https?:)?//""", re.I
)


def _read_json(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise ValueError(f"NUL byte in {path}")
    value = json.loads(raw.decode("utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_path(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _source_map(experiment: dict[str, Any]) -> dict[str, Path]:
    return {
        str(record["id"]): Path(str(record["source"])).resolve()
        for record in experiment.get("records", [])
        if isinstance(record, dict)
        and record.get("status") == "COMPLETED"
        and record.get("id")
        and record.get("source")
    }


def _rerender_png_sha256(
    pdf: Any,
    page_number: int,
    *,
    dpi: float,
) -> str:
    page = pdf[page_number - 1]
    try:
        bitmap = page.render(
            scale=dpi / 72.0,
            draw_annots=True,
            rev_byteorder=True,
        )
        try:
            stream = io.BytesIO()
            bitmap.to_pil().save(stream, format="PNG")
            return _sha256_bytes(stream.getvalue())
        finally:
            bitmap.close()
    finally:
        page.close()


def audit(
    richtext_root: Path,
    experiment_path: Path,
) -> dict[str, Any]:
    import pypdfium2

    manifest = _read_json(richtext_root / "manifest.json")
    raw_root = Path(str(manifest["raw_root"])).resolve()
    experiment = _read_json(experiment_path)
    sources = _source_map(experiment)
    records: list[dict[str, Any]] = []
    totals = {
        "documents": 0,
        "blocks": 0,
        "copy_controls": 0,
        "formulas": 0,
        "formula_annotations": 0,
        "region_images": 0,
        "embedded_region_images": 0,
        "facsimile_pages": 0,
        "embedded_facsimile_pages": 0,
        "pixel_hash_matches": 0,
        "independent_rerender_hash_matches": 0,
        "remote_references": 0,
        "invalid_unicode_documents": 0,
    }
    failures: list[str] = []

    for manifest_record in manifest.get("records", []):
        document_id = str(manifest_record["document_id"])
        destination = richtext_root / document_id
        document = _read_json(destination / "document.json")
        validate_document(document)
        html_value = (destination / "document.html").read_bytes().decode(
            "utf-8", errors="strict"
        )
        if "\ufffd" in html_value or "\x00" in html_value:
            totals["invalid_unicode_documents"] += 1
        validate_html(document, html_value)
        source_pdf = sources[document_id]
        if _sha256_path(source_pdf) != str(document["source"]["sha256"]):
            raise ValueError(f"source hash mismatch: {document_id}")

        blocks = document["blocks"]
        formulas = [block for block in blocks if block["type"] == "formula"]
        images = [block for block in blocks if block["type"] == "image"]
        copy_controls = html_value.count('class="block-copy"')
        annotations = html_value.count(
            'annotation encoding="application/x-tex"'
        )
        embedded_images = 0
        for block in images:
            provenance = block.get("provenance")
            source_asset = (
                provenance.get("source_asset")
                if isinstance(provenance, dict)
                else None
            )
            asset = (
                (raw_root / str(source_asset)).resolve()
                if source_asset
                else None
            )
            if asset is not None and asset.is_file():
                embedded_images += 1

        facsimile = document.get("facsimile")
        if not isinstance(facsimile, dict):
            raise ValueError(f"facsimile metadata missing: {document_id}")
        dpi = float(facsimile["dpi"])
        pages = facsimile.get("pages")
        if not isinstance(pages, list):
            raise TypeError(f"facsimile pages invalid: {document_id}")
        pdf = pypdfium2.PdfDocument(str(source_pdf))
        page_results: list[dict[str, Any]] = []
        try:
            for item in pages:
                page_number = int(item["page"])
                asset = (raw_root / str(item["source_asset"])).resolve()
                pixel_hash = _sha256_path(asset)
                recorded_hash = str(item["png_sha256"])
                rerendered_hash = _rerender_png_sha256(
                    pdf, page_number, dpi=dpi
                )
                hash_match = pixel_hash == recorded_hash
                rerender_match = rerendered_hash == recorded_hash
                if not hash_match:
                    failures.append(
                        f"{document_id}:p{page_number}:recorded-pixel-hash"
                    )
                if not rerender_match:
                    failures.append(
                        f"{document_id}:p{page_number}:independent-rerender-hash"
                    )
                if hash_match:
                    totals["pixel_hash_matches"] += 1
                if rerender_match:
                    totals["independent_rerender_hash_matches"] += 1
                if (
                    html_value.count(
                        f'data-facsimile-page="{page_number}"'
                    )
                    == 1
                    and f'data-png-sha256="{recorded_hash}"' in html_value
                ):
                    totals["embedded_facsimile_pages"] += 1
                else:
                    failures.append(
                        f"{document_id}:p{page_number}:html-facsimile"
                    )
                page_results.append(
                    {
                        "page": page_number,
                        "recorded_png_sha256": recorded_hash,
                        "asset_hash_match": hash_match,
                        "independent_rerender_hash_match": rerender_match,
                    }
                )
        finally:
            pdf.close()

        remote_count = len(REMOTE_REFERENCE.findall(html_value))
        if copy_controls != len(blocks):
            failures.append(f"{document_id}:copy-control-count")
        if annotations != len(formulas):
            failures.append(f"{document_id}:formula-annotation-count")
        if embedded_images != len(images):
            failures.append(f"{document_id}:region-image-asset")
        if remote_count:
            failures.append(f"{document_id}:remote-reference")

        totals["documents"] += 1
        totals["blocks"] += len(blocks)
        totals["copy_controls"] += copy_controls
        totals["formulas"] += len(formulas)
        totals["formula_annotations"] += annotations
        totals["region_images"] += len(images)
        totals["embedded_region_images"] += embedded_images
        totals["facsimile_pages"] += len(pages)
        totals["remote_references"] += remote_count
        records.append(
            {
                "document_id": document_id,
                "source_pdf_sha256_verified": True,
                "blocks": len(blocks),
                "copy_controls": copy_controls,
                "formulas": len(formulas),
                "formula_annotations": annotations,
                "region_images": len(images),
                "embedded_region_images": embedded_images,
                "facsimile_pages": page_results,
                "status": "VALIDATED",
            }
        )

    expected_documents = int(manifest["document_count"])
    if totals["documents"] != expected_documents:
        failures.append("manifest:document-count")
    return {
        "schema_version": "1.0",
        "status": "COMPLETED" if not failures else "FAILED",
        "richtext_manifest": str((richtext_root / "manifest.json").resolve()),
        "experiment": str(experiment_path.resolve()),
        "policy": {
            "source_pdf_hash_verified": True,
            "pixel_hash_recorded": True,
            "independent_same_renderer_rerender": True,
            "facsimile_affects_semantic_score": False,
            "frozen_holdout_used": False,
        },
        "totals": totals,
        "failures": failures,
        "records": records,
        "interpretation": {
            "proves": (
                "Every declared facsimile asset is byte-identical to an "
                "independent PDFium rerender under the pinned local settings."
            ),
            "does_not_prove": (
                "Semantic transcription accuracy, editable layout fidelity, "
                "font identity, or equivalence across different PDF renderers."
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit full-page facsimiles and semantic rich-text HTML."
    )
    parser.add_argument("richtext_root", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.richtext_root.resolve(), args.experiment.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "totals": result["totals"],
                "failures": result["failures"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if result["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
