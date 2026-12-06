from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def block_hashes(plan: dict[str, Any], crops: dict[str, Any]) -> dict[str, str]:
    crop_by_job = {
        str(item.get("job_id") or ""): str(item.get("sha256") or "")
        for item in crops.get("rendered_regions", [])
        if isinstance(item, dict)
    }
    return {
        str(job.get("block_id") or ""): crop_by_job.get(str(job.get("job_id") or ""), "")
        for job in plan.get("region_jobs", [])
        if isinstance(job, dict) and job.get("role") == "residual-formula"
    }


def compare(
    old_plan: dict[str, Any],
    old_crops: dict[str, Any],
    new_plan: dict[str, Any],
    new_crops: dict[str, Any],
) -> dict[str, Any]:
    old = block_hashes(old_plan, old_crops)
    new = block_hashes(new_plan, new_crops)
    common = sorted(set(old) & set(new))
    changed = [block for block in common if old[block] != new[block]]
    return {
        "schema_version": "falconest-residual-crop-compatibility-1.0",
        "status": "COMPATIBLE" if not changed else "INCOMPATIBLE",
        "old_formula_blocks": len(old),
        "new_formula_blocks": len(new),
        "common_blocks": len(common),
        "identical_crop_sha256": len(common) - len(changed),
        "changed_crop_sha256": len(changed),
        "changed_blocks": changed,
        "removed_blocks": sorted(set(old) - set(new)),
        "added_blocks": sorted(set(new) - set(old)),
        "reuse_allowed_for_common_blocks": not changed,
        "claim_boundary": (
            "Compatibility authorizes reuse only for the same block_id with identical crop "
            "SHA-256. It does not validate any recognition candidate."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old-plan", required=True, type=Path)
    parser.add_argument("--old-crops", required=True, type=Path)
    parser.add_argument("--new-plan", required=True, type=Path)
    parser.add_argument("--new-crops", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = compare(
        read_object(args.old_plan),
        read_object(args.old_crops),
        read_object(args.new_plan),
        read_object(args.new_crops),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "COMPATIBLE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
