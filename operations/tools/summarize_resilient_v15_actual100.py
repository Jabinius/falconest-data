from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _check(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(
        (
            item
            for item in report.get("checks", [])
            if isinstance(item, dict) and item.get("name") == name
        ),
        {},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize the v1.5 actual 100-page run.")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("copy_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run_dir = args.run_dir.resolve()
    run = _read(run_dir / "run.json")
    document = _read(run_dir / "document.json")
    route = _read(run_dir / "raw" / "conversion-route.json")
    validation = _read(run_dir / "validation" / "report.json")
    copy = _read(args.copy_report.resolve())
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    pages = sorted(
        {
            int(item.get("page") or 0)
            for item in blocks
            if int(item.get("page") or 0) > 0
        }
    )
    block_types: dict[str, int] = {}
    for block in blocks:
        name = str(block.get("type") or "unknown")
        block_types[name] = block_types.get(name, 0) + 1
    replacement_characters = sum(
        path.read_text(encoding="utf-8", errors="strict").count("\ufffd")
        for path in (
            run_dir / "document.json",
            run_dir / "document.md",
            run_dir / "document.html",
            run_dir / "document.txt",
        )
    )
    formula = _check(validation, "formula_structure")
    formula_repair = _check(validation, "formula_repairs")
    image = _check(validation, "image_description_coverage")
    natural = _check(validation, "natural_language_coverage")
    result = {
        "schema_version": "resilient-v15-actual100-summary-v1",
        "status": run.get("status"),
        "framework": run.get("framework"),
        "version": run.get("version"),
        "mode": run.get("mode"),
        "source_sha256": run.get("source_sha256"),
        "offline": run.get("offline"),
        "page_count": int(document.get("source", {}).get("page_count") or 0),
        "represented_pages": len(pages),
        "blocks": len(blocks),
        "block_types": block_types,
        "elapsed_seconds": float(run.get("elapsed_seconds") or 0),
        "hard_budget_seconds": 1800,
        "within_time_budget": float(run.get("elapsed_seconds") or 0) <= 1800,
        "route": {
            "selected": route.get("selected"),
            "risk_pages": route.get("region_risk_pages", []),
            "risk_page_count": len(route.get("region_risk_pages", [])),
            "risk_counts": route.get("region_risk_profile", {}).get("risk_page_counts", {}),
            "risk_error": route.get("region_risk_error"),
            "gold_used": route.get("gold_used"),
        },
        "validation": {
            "summary": validation.get("summary", {}),
            "formula": formula,
            "formula_repairs": formula_repair,
            "images": image,
            "natural_language": natural,
        },
        "replacement_characters": replacement_characters,
        "copy": {
            "status": copy.get("status"),
            "browsers": [item.get("browser") for item in copy.get("browsers", [])],
            "gates": copy.get("gates", {}),
            "blocks": (
                copy.get("browsers", [{}])[0].get("structure", {}).get("blocks", 0)
                if copy.get("browsers")
                else 0
            ),
        },
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "This is an actual 100-page runtime and artifact-completeness result on one "
            "formula-heavy textbook. It is not a frozen semantic holdout. Image descriptions, "
            "four formula structures and hundreds of natural-language narrations still require "
            "review, so time compliance is not quality acceptance."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": result["status"],
        "pages": result["represented_pages"],
        "seconds": result["elapsed_seconds"],
        "copy": result["copy"]["status"],
        "replacement_characters": result["replacement_characters"],
    }))


if __name__ == "__main__":
    main()
