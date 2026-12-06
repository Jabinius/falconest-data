from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Materialize one diagnostic OCR text override.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("base_outputs", type=Path)
    parser.add_argument("specialist_experiment", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--item-id", required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite diagnostic candidate: {args.output}")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8", errors="strict"))
    if manifest.get("status") != "OPENED_DIAGNOSTIC_NOT_HOLDOUT":
        raise ValueError("override is restricted to the opened diagnostic manifest")
    specialist = json.loads(args.specialist_experiment.read_text(encoding="utf-8", errors="strict"))
    records = specialist.get("records", [])
    if len(records) != 1 or records[0].get("status") != "COMPLETED":
        raise ValueError("specialist experiment must contain one completed page")
    item = next(item for item in manifest["items"] if item.get("id") == args.item_id)
    relative = Path(str(item.get("local_path"))).with_suffix(".md")
    shutil.copytree(args.base_outputs, args.output)
    target = args.output / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    text = str(records[0].get("text") or "")
    target.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")
    provenance = {
        "schema_version": "olmocr-opened-diagnostic-override-v1",
        "status": "DIAGNOSTIC_NOT_HOLDOUT",
        "promotion_eligible": False,
        "manifest": str(args.manifest.resolve()),
        "base_outputs": str(args.base_outputs.resolve()),
        "specialist_experiment": str(args.specialist_experiment.resolve()),
        "specialist_experiment_sha256": _sha256(args.specialist_experiment),
        "item_id": args.item_id,
        "target": str(target),
        "target_sha256": _sha256(target),
        "gold_used_to_generate_output": False,
        "claim_boundary": (
            "This candidate replaces one already-opened diagnostic page with a frozen "
            "specialist output. It is not an unseen holdout and cannot support promotion."
        ),
    }
    (args.output / "diagnostic-override.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": provenance["status"], "target": str(target)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
