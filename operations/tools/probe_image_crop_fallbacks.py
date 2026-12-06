"""Probe source-PDF crop fallbacks for image blocks.

The crops preserve visual evidence only. They are not image descriptions and
are never written back into the primary semantic fields or benchmark scores.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pdf2image import convert_from_path


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_poppler() -> Path | None:
    candidates = (
        Path(r"C:\Users\Jabin\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\poppler\Library\bin"),
        Path(r"C:\Program Files\poppler\Library\bin"),
    )
    return next((path for path in candidates if (path / "pdftoppm.exe").is_file()), None)


def probe(
    run_dir: Path,
    crop_dir: Path,
    *,
    poppler_path: Path | None = None,
    dpi: int = 144,
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    crop_dir = crop_dir.resolve()
    document = _read(run_dir / "document.json")
    run = _read(run_dir / "run.json")
    source_pdf = Path(str(run.get("source") or "")).resolve()
    if not source_pdf.is_file():
        raise FileNotFoundError(source_pdf)
    source_sha = _sha256(source_pdf)
    blocks = [
        block
        for block in document.get("blocks", [])
        if isinstance(block, dict) and block.get("type") == "image"
    ]
    by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for block in blocks:
        page = int(block.get("page") or block.get("provenance", {}).get("page") or 0)
        if page > 0:
            by_page[page].append(block)
    crop_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    renderer = str(poppler_path or _default_poppler() or "")
    for page_number, page_blocks in sorted(by_page.items()):
        pages = convert_from_path(
            str(source_pdf),
            dpi=dpi,
            first_page=page_number,
            last_page=page_number,
            fmt="png",
            poppler_path=renderer or None,
            thread_count=1,
        )
        if not pages:
            for block in page_blocks:
                rows.append({"block_id": str(block.get("id") or ""), "page": page_number, "status": "PAGE_RENDER_EMPTY"})
            continue
        image = pages[0]
        for block in page_blocks:
            block_id = str(block.get("id") or "")
            provenance = block.get("provenance") if isinstance(block.get("provenance"), dict) else {}
            bbox = block.get("bbox")
            page_width = float(provenance.get("source_page_width") or image.width)
            page_height = float(provenance.get("source_page_height") or image.height)
            if not isinstance(bbox, list) or len(bbox) != 4 or page_width <= 0 or page_height <= 0:
                rows.append({"block_id": block_id, "page": page_number, "status": "BBOX_INVALID"})
                continue
            x0, y0, x1, y1 = (float(value) for value in bbox)
            left = max(0, min(image.width - 1, round(x0 / page_width * image.width)))
            top = max(0, min(image.height - 1, round(y0 / page_height * image.height)))
            right = max(left + 1, min(image.width, round(x1 / page_width * image.width)))
            bottom = max(top + 1, min(image.height, round(y1 / page_height * image.height)))
            target = crop_dir / f"{block_id}.png"
            image.crop((left, top, right, bottom)).save(target, format="PNG")
            rows.append(
                {
                    "block_id": block_id,
                    "page": page_number,
                    "status": "CROP_GENERATED",
                    "bbox_source": [x0, y0, x1, y1],
                    "pixel_box": [left, top, right, bottom],
                    "width": right - left,
                    "height": bottom - top,
                    "asset": str(target),
                    "sha256": _sha256(target),
                }
            )
    generated = [row for row in rows if row["status"] == "CROP_GENERATED"]
    return {
        "schema_version": "falconest-image-crop-fallback-probe-1.0",
        "status": "NON_SCORING_CROP_FALLBACK_PROBE" if len(generated) == len(blocks) else "CROP_FALLBACK_INCOMPLETE",
        "created_at": datetime.now(UTC).isoformat(),
        "run_dir": str(run_dir),
        "source_pdf": str(source_pdf),
        "source_sha256": source_sha,
        "source_sha256_matches_run": source_sha == str(run.get("source_sha256") or ""),
        "dpi": dpi,
        "image_blocks": len(blocks),
        "pages_rendered": len(by_page),
        "crops_generated": len(generated),
        "crop_coverage": len(generated) / len(blocks) if blocks else 1.0,
        "crop_dir": str(crop_dir),
        "items": rows,
        "score_eligible": False,
        "primary_semantics_changed": False,
        "claim_boundary": (
            "Crops are visual source-PDF evidence derived from the existing image bbox. "
            "They do not describe image content, repair OCR, change copy text, or establish "
            "image semantic accuracy; Human Gold remains required."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--crop-dir", type=Path, required=True)
    parser.add_argument("--poppler-path", type=Path)
    parser.add_argument("--dpi", type=int, default=144)
    args = parser.parse_args()
    result = probe(
        args.run_dir,
        args.crop_dir,
        poppler_path=args.poppler_path,
        dpi=args.dpi,
    )
    args.output.resolve().write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "NON_SCORING_CROP_FALLBACK_PROBE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
