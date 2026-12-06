"""Build a non-scoring rich-text export using source-PDF image crop fallbacks."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from pathlib import Path
from typing import Any

from pipeline.export.unified import render_document_outputs


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def build(run_dir: Path, crop_report: Path, output_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    output_dir = output_dir.resolve()
    report = _read(crop_report)
    document = copy.deepcopy(_read(run_dir / "document.json"))
    crop_by_id = {
        str(item.get("block_id") or ""): item
        for item in report.get("items", [])
        if isinstance(item, dict) and item.get("status") == "CROP_GENERATED"
    }
    if output_dir.exists():
        shutil.rmtree(output_dir)
    raw_root = output_dir / "raw"
    raw_root.mkdir(parents=True, exist_ok=True)
    crop_target = raw_root / "image-crop-fallback"
    crop_target.mkdir(parents=True, exist_ok=True)
    for block_id, item in crop_by_id.items():
        source = Path(str(item.get("asset") or ""))
        if source.is_file():
            shutil.copy2(source, crop_target / source.name)
    formula_source = run_dir / "raw" / "formula-visual-fallback"
    if formula_source.is_dir():
        shutil.copytree(formula_source, raw_root / "formula-visual-fallback")

    attached = 0
    for block in document.get("blocks", []):
        if not isinstance(block, dict) or block.get("type") != "image":
            continue
        block_id = str(block.get("id") or "")
        item = crop_by_id.get(block_id)
        if not item:
            continue
        block["image_visual_fallback"] = {
            "source_asset": f"image-crop-fallback/{block_id}.png",
            "sha256": str(item.get("sha256") or ""),
            "source_page": int(item.get("page") or 0),
            "bbox_source": item.get("bbox_source"),
            "selected": False,
            "requires_review": True,
            "provenance": "source_pdf_bbox_crop",
        }
        attached += 1
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "document.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    run_meta = _read(run_dir / "run.json")
    run_meta["run_id"] = f"{run_meta.get('run_id', 'run')}-image-crop-fallback"
    run_meta["status"] = "COMPLETED_NON_SCORING_DERIVED_EXPORT"
    run_meta["crop_fallback_attached"] = attached
    (output_dir / "run.json").write_text(
        json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output_dir / "assets").mkdir(exist_ok=True)
    render_document_outputs(document, output_dir, raw_root)
    return {
        "status": "NON_SCORING_DERIVED_EXPORT_BUILT",
        "output_dir": str(output_dir),
        "image_blocks": sum(
            block.get("type") == "image"
            for block in document.get("blocks", [])
            if isinstance(block, dict)
        ),
        "crop_fallback_attached": attached,
        "primary_semantics_changed": False,
        "score_eligible": False,
        "claim_boundary": (
            "This derived export uses source-PDF bbox crops as explicitly marked visual "
            "fallbacks. It does not select image descriptions, alter copy semantics, or "
            "establish image semantic accuracy."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("crop_report", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    result = build(args.run_dir, args.crop_report, args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
