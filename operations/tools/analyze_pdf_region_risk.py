from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.routing.pdf_region_risk import analyze_page, analyze_pdf


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract Gold-free PDF region-routing risks.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=("dev", "holdout", "all"), default="dev")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8", errors="strict"))
    items = [
        item
        for item in manifest["items"]
        if args.split == "all" or item.get("split") == args.split
    ]
    documents = []
    for item in items:
        source = args.dataset_root / str(item.get("local_path") or item.get("pdf_path"))
        result = analyze_pdf(source.resolve())
        result.update({"id": item.get("id"), "category": item.get("category"), "split": item.get("split")})
        documents.append(result)
    output = {
        "schema_version": "pdf-region-risk-v0",
        "status": "DIAGNOSTIC_NOT_FROZEN",
        "split": args.split,
        "documents": documents,
        "gold_used": False,
        "claim_boundary": (
            "Heuristic source-PDF features identify specialist candidates only. They are not "
            "semantic confidence, do not select between candidate outputs, and are not frozen "
            "for the next unseen holdout."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"documents": len(documents), "gold_used": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
