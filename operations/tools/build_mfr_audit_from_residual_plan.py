from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def build_audit(
    plan: dict[str, Any],
    crop_manifest: dict[str, Any],
    *,
    plan_path: Path,
    crop_manifest_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    crops = {
        str(item.get("job_id") or ""): item
        for item in crop_manifest.get("rendered_regions", [])
        if isinstance(item, dict)
    }
    items: list[dict[str, Any]] = []
    for job in plan.get("region_jobs", []):
        if not isinstance(job, dict) or job.get("role") != "residual-formula":
            continue
        job_id = str(job.get("job_id") or "")
        crop = crops.get(job_id)
        formulas = job.get("formula_candidates", [])
        if crop is None or not formulas:
            raise ValueError(f"Missing crop or formula metadata for {job_id}")
        asset_path = crop_manifest_path.parent / "crops" / str(crop.get("asset") or "")
        if not asset_path.is_file():
            raise FileNotFoundError(asset_path)
        for index, formula in enumerate(formulas):
            if not isinstance(formula, dict):
                continue
            kind = str(formula.get("kind") or "")
            items.append(
                {
                    "id": f"{job_id}-f{index}",
                    "job_id": job_id,
                    "latex": str(formula.get("latex") or ""),
                    "display": kind == "display",
                    "kind": kind,
                    "status": "MAPPED",
                    "block_id": str(job.get("block_id") or ""),
                    "block_type": "formula" if kind == "display" else "inline-formula",
                    "page": int(job.get("page") or 0),
                    "pdf_bbox": job.get("bbox_pdf"),
                    "crop": os.path.relpath(asset_path, output_path.parent),
                    "crop_sha256": str(crop.get("sha256") or ""),
                    "selection_reasons": job.get("reasons", []),
                    "gold_used": False,
                }
            )
    return {
        "schema_version": "falconest-mfr-residual-audit-1.0",
        "status": "READY_FOR_OFFLINE_MFR_CANDIDATES",
        "created_at": datetime.now(UTC).isoformat(),
        "source_sha256": plan.get("source_sha256"),
        "page_count": plan.get("page_count"),
        "plan": str(plan_path),
        "crop_manifest": str(crop_manifest_path),
        "gold_used": False,
        "failure_count": len(items),
        "mapped_count": len(items),
        "items": items,
        "claim_boundary": (
            "The audit maps every formula residual to the same frozen crop without Gold. "
            "It authorizes candidate generation only, never replacement or accuracy claims."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--crop-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    plan_path = args.plan.resolve()
    crop_manifest_path = args.crop_manifest.resolve()
    output_path = args.output.resolve()
    audit = build_audit(
        read_object(plan_path),
        read_object(crop_manifest_path),
        plan_path=plan_path,
        crop_manifest_path=crop_manifest_path,
        output_path=output_path,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"items": len(audit["items"]), "status": audit["status"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
