from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pdfplumber


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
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


def _unpadded_pdf_bbox(item: dict[str, Any]) -> tuple[float, float, float, float]:
    x0, top, x1, bottom = [float(value) for value in item["raw_bbox"]]
    raw_width, raw_height = [float(value) for value in item["raw_page_size"]]
    pdf_width, pdf_height = [float(value) for value in item["pdf_page_size"]]
    return (
        x0 * pdf_width / raw_width,
        top * pdf_height / raw_height,
        x1 * pdf_width / raw_width,
        bottom * pdf_height / raw_height,
    )


def build(
    audit_path: Path,
    output_dir: Path,
    *,
    dpi: int,
    padding_points: float,
) -> dict[str, Any]:
    audit_path = audit_path.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite assets: {output_dir}")
    output_dir.mkdir(parents=True)
    audit = _read_object(audit_path)
    source_pdf = Path(str(audit["source_pdf"])).resolve()
    records: list[dict[str, Any]] = []

    with pdfplumber.open(source_pdf) as pdf:
        for item in audit.get("items", []):
            if (
                not isinstance(item, dict)
                or item.get("status") != "MAPPED"
                or not bool(item.get("display"))
            ):
                continue
            page_number = int(item["page"])
            page = pdf.pages[page_number - 1]
            x0, top, x1, bottom = _unpadded_pdf_bbox(item)
            words = page.extract_words(x_tolerance=1, y_tolerance=3)
            band_words = [
                word
                for word in words
                if min(bottom, float(word["bottom"]))
                - max(top, float(word["top"]))
                > 0
            ]
            expanded_left = min(
                [x0, *[float(word["x0"]) for word in band_words]]
            )
            crop_bbox = (
                max(0.0, expanded_left - padding_points),
                max(0.0, top - padding_points),
                min(float(page.width), x1 + padding_points),
                min(float(page.height), bottom + padding_points),
            )
            name = f"{item['id']}-p{page_number}-{item['block_id']}-source.png"
            destination = output_dir / name
            page.crop(crop_bbox).to_image(
                resolution=dpi,
                antialias=True,
            ).save(destination)
            records.append(
                {
                    "formula_id": str(item["id"]),
                    "block_id": str(item["block_id"]),
                    "page": page_number,
                    "asset": name,
                    "sha256": _sha256(destination),
                    "bytes": destination.stat().st_size,
                    "pixel_width": None,
                    "source_raw_bbox": item["raw_bbox"],
                    "source_pdf_bbox_unpadded": [
                        round(value, 3) for value in (x0, top, x1, bottom)
                    ],
                    "fallback_pdf_bbox": [
                        round(value, 3) for value in crop_bbox
                    ],
                    "left_expanded_from_object_layer": expanded_left < x0,
                }
            )

    from PIL import Image

    for record in records:
        with Image.open(output_dir / str(record["asset"])) as image:
            record["pixel_width"] = image.width
            record["pixel_height"] = image.height

    report = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "created_at": datetime.now(UTC).isoformat(),
        "source_pdf": str(source_pdf),
        "source_sha256": _sha256(source_pdf),
        "source_audit": str(audit_path),
        "source_audit_sha256": _sha256(audit_path),
        "selection": "all mapped residual display-formula failures",
        "gold_used": False,
        "holdout_used": False,
        "dpi": dpi,
        "padding_points": padding_points,
        "asset_count": len(records),
        "records": records,
        "claim_boundary": (
            "These crops preserve source appearance for HTML fallback. They do "
            "not provide formula transcription Gold or semantic correctness."
        ),
    }
    _write_object(output_dir / "manifest.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--padding-points", type=float, default=2.0)
    args = parser.parse_args()
    report = build(
        args.audit,
        args.output_dir,
        dpi=args.dpi,
        padding_points=args.padding_points,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
