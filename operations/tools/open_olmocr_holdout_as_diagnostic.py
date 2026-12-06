from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def derive(source: Path, seal: Path, output: Path) -> dict[str, Any]:
    manifest = json.loads(source.read_text(encoding="utf-8", errors="strict"))
    sealed = json.loads(seal.read_text(encoding="utf-8", errors="strict"))
    if sealed.get("status") != "SEALED_FAILED_ACCEPTANCE":
        raise ValueError("opened holdout must be sealed before diagnostic reuse")
    holdout = [item for item in manifest.get("items", []) if item.get("split") == "holdout"]
    if len(holdout) != int(sealed.get("summary", {}).get("expected_pages") or 0):
        raise ValueError("sealed page count does not match source holdout")
    items = []
    for original in holdout:
        item = dict(original)
        item["split"] = "dev"
        item["original_split"] = "holdout"
        item["diagnostic_only"] = True
        item["promotion_eligible"] = False
        items.append(item)
    type_counts: dict[str, int] = {}
    for item in items:
        for name, count in item.get("type_counts", {}).items():
            type_counts[str(name)] = type_counts.get(str(name), 0) + int(count or 0)
    result = {
        "schema_version": "opened-holdout-diagnostic-v1",
        "dataset": manifest.get("dataset"),
        "status": "OPENED_DIAGNOSTIC_NOT_HOLDOUT",
        "source_manifest": str(source),
        "source_manifest_sha256": _sha256(source),
        "source_seal": str(seal),
        "source_seal_sha256": _sha256(seal),
        "selection": {
            "count": len(items),
            "dev_count": len(items),
            "holdout_count": 0,
            "type_counts": type_counts,
        },
        "items": items,
        "holdout": False,
        "promotion_eligible": False,
        "claim_boundary": (
            "These pages were the already-opened and sealed olmOCR round-1 holdout. "
            "They are now development diagnostics, must never be described as unseen, "
            "and cannot support promotion or generalization claims."
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Relabel a sealed opened holdout as diagnostic data.")
    parser.add_argument("source", type=Path)
    parser.add_argument("seal", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = derive(args.source.resolve(), args.seal.resolve(), args.output.resolve())
    print(json.dumps({"status": result["status"], "items": len(result["items"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
