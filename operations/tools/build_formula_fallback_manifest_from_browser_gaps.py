from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(source_manifest_path: Path, browser_audit_path: Path, output_dir: Path) -> dict[str, Any]:
    source_manifest_path = source_manifest_path.resolve()
    browser_audit_path = browser_audit_path.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite output directory: {output_dir}")

    source = _read_object(source_manifest_path)
    audit = _read_object(browser_audit_path)
    browsers = audit.get("browsers")
    if not isinstance(browsers, list) or len(browsers) < 2:
        raise ValueError("Browser audit must contain at least two browser results")
    if audit.get("gates", {}).get("every_formula_block_has_katex_or_source_fallback") is not False:
        raise ValueError("Browser audit does not record a formula-presentation failure")

    gap_sets: list[set[str]] = []
    for browser in browsers:
        gaps = browser.get("structure", {}).get("formulaPresentationGaps", [])
        ids = {str(item.get("id")) for item in gaps if item.get("id")}
        if not ids:
            raise ValueError("A browser result has no identified formula-presentation gaps")
        gap_sets.append(ids)
    if any(ids != gap_sets[0] for ids in gap_sets[1:]):
        raise ValueError("Formula-presentation gaps disagree across browsers")
    selected_ids = gap_sets[0]

    source_records = {
        str(record.get("block_id")): record
        for record in source.get("records", [])
        if isinstance(record, dict) and record.get("block_id")
    }
    missing = sorted(selected_ids - source_records.keys())
    if missing:
        raise ValueError(f"Source fallback assets are missing blocks: {missing}")

    output_dir.mkdir(parents=True)
    records: list[dict[str, Any]] = []
    for block_id in sorted(selected_ids):
        record = dict(source_records[block_id])
        asset = source_manifest_path.parent / str(record["asset"])
        if not asset.is_file():
            raise FileNotFoundError(asset)
        actual_hash = _sha256(asset)
        if actual_hash != record.get("sha256"):
            raise ValueError(f"Asset hash mismatch for {block_id}")
        destination = output_dir / asset.name
        shutil.copy2(asset, destination)
        record["asset"] = destination.name
        records.append(record)

    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "created_at": datetime.now(UTC).isoformat(),
        "source_pdf": source.get("source_pdf"),
        "source_sha256": source.get("source_sha256"),
        "source_asset_manifest": str(source_manifest_path),
        "source_asset_manifest_sha256": _sha256(source_manifest_path),
        "browser_audit": str(browser_audit_path),
        "browser_audit_sha256": _sha256(browser_audit_path),
        "selection": "formula blocks missing both KaTeX and source-facsimile presentation in every audited browser",
        "gold_used": False,
        "holdout_used": False,
        "dpi": source.get("dpi"),
        "padding_points": source.get("padding_points"),
        "asset_count": len(records),
        "records": records,
        "claim_boundary": (
            "These source-PDF crops close browser presentation gaps only. They do not "
            "establish exact LaTeX or mathematical semantics; copied LaTeX must remain review-only."
        ),
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_manifest", type=Path)
    parser.add_argument("browser_audit", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    result = build(args.source_manifest, args.browser_audit, args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
