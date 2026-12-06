from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.routing.specialist_budget import schedule_dense_tiny_glm450


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _pages(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        page
        for document in report.get("documents", [])
        if isinstance(document, dict)
        for page in document.get("pages", [])
        if isinstance(page, dict)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Report dense-tiny GLM budget schedules.")
    parser.add_argument("dev_risk", type=Path)
    parser.add_argument("opened_risk", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    dev = _pages(_read(args.dev_risk))
    opened = _pages(_read(args.opened_risk))
    template = next(page for page in [*dev, *opened] if page.get("risks", {}).get("dense_tiny_raster"))
    worst_case = [
        {**template, "page": page_number}
        for page_number in range(1, 101)
    ]
    result = {
        "schema_version": "dense-tiny-glm450-budget-report-v1",
        "status": "DEVELOPMENT_POLICY_NOT_FROZEN",
        "dev14": schedule_dense_tiny_glm450(dev),
        "opened_diagnostic7": schedule_dense_tiny_glm450(opened),
        "synthetic_all_dense_100p": schedule_dense_tiny_glm450(worst_case),
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "The 100-page all-dense schedule is a cost-model stress calculation, not a model "
            "inference run. The seven opened pages are diagnostic, not unseen."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "dev_selected": len(result["dev14"]["selected_pages"]),
        "opened_selected": len(result["opened_diagnostic7"]["selected_pages"]),
        "all_dense_100p_selected": len(result["synthetic_all_dense_100p"]["selected_pages"]),
        "all_dense_100p_seconds": result["synthetic_all_dense_100p"]["budget"]["conservative_seconds"],
    }))


if __name__ == "__main__":
    main()
