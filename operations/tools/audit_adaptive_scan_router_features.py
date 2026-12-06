from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from pipeline.adapters.resilient_local_pdf import ResilientLocalPdfAdapter
from pipeline.routing.pdf_region_risk import analyze_pdf


def _summary(source: Path) -> dict[str, Any]:
    native = ResilientLocalPdfAdapter._native_text_profile(source)
    region = analyze_pdf(source)
    risks: Counter[str] = Counter()
    numeric: dict[str, list[float]] = {}
    raster_numeric: dict[str, list[float]] = {}
    for page in region.get("pages", []):
        if not isinstance(page, dict):
            continue
        risks.update(
            name
            for name, enabled in page.get("risks", {}).items()
            if enabled
        )
        for name, value in page.get("features", {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric.setdefault(name, []).append(float(value))
        for name, value in page.get("raster_features", {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                raster_numeric.setdefault(name, []).append(float(value))
    return {
        "source": str(source.resolve()),
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "pages": int(native.get("page_count") or 0),
        "scan_candidate_pages": native.get("scan_candidate_pages", []),
        "scan_page_ratio": float(native.get("scan_page_ratio") or 0),
        "risk_counts": dict(sorted(risks.items())),
        "feature_means": {
            name: sum(values) / len(values)
            for name, values in sorted(numeric.items())
            if values
        },
        "feature_min": {
            name: min(values)
            for name, values in sorted(numeric.items())
            if values
        },
        "feature_max": {
            name: max(values)
            for name, values in sorted(numeric.items())
            if values
        },
        "raster_feature_means": {
            name: sum(values) / len(values)
            for name, values in sorted(raster_numeric.items())
            if values
        },
        "raster_feature_min": {
            name: min(values)
            for name, values in sorted(raster_numeric.items())
            if values
        },
        "raster_feature_max": {
            name: max(values)
            for name, values in sorted(raster_numeric.items())
            if values
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "schema_version": "falconest-adaptive-scan-router-feature-audit-1.0",
        "status": "DEVELOPMENT_GOLD_FREE_FEATURE_AUDIT",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used": False,
        "holdout_used": False,
        "documents": [_summary(path.resolve()) for path in args.source],
        "claim_boundary": (
            "These are source-PDF routing features only. They do not establish OCR "
            "correctness and must not be tuned on an opened holdout."
        ),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            [
                {
                    "source": Path(item["source"]).parent.name,
                    "pages": item["pages"],
                    "scan_page_ratio": item["scan_page_ratio"],
                    "risk_counts": item["risk_counts"],
                    "feature_means": item["feature_means"],
                    "raster_feature_means": item["raster_feature_means"],
                }
                for item in report["documents"]
            ],
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
