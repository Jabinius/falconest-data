#!/usr/bin/env python3
"""Build a same-page MinerU/Docling structure matrix from preserved evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json"
DEFAULT_COMPLEMENTARITY = ROOT / "benchmarks/reports/omnidocbench-dev-mineru-docling-cross-parser-complementarity-20260803.json"
DEFAULT_MINERU_RUN = ROOT / "benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high/merged-experiment-short-root.json"
DEFAULT_DOCLING_RUN = ROOT / "benchmarks/runs/omnidocbench-dev70-docling-20260803/20260803T110008Z-source-docling-standard-accurate-249301a9/run.json"
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/structure40-mineru-docling-same-page-matrix-v1-20260805.json"


def read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source(path: Path) -> dict[str, str]:
    return {"path": str(path.resolve()), "sha256": sha(path.resolve())}


def summary(values: list[float]) -> dict[str, float | int]:
    return {
        "pages": len(values),
        "mean_quality": statistics.fmean(values),
        "median_quality": statistics.median(values),
        "minimum_quality": min(values),
        "maximum_quality": max(values),
    }


def build(
    manifest_path: Path,
    complementarity_path: Path,
    mineru_run_path: Path,
    docling_run_path: Path,
    budget_seconds_per_100_pages: float = 1800.0,
) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    complementarity_path = complementarity_path.resolve()
    mineru_run_path = mineru_run_path.resolve()
    docling_run_path = docling_run_path.resolve()
    manifest = read(manifest_path)
    comparison = read(complementarity_path)
    mineru_run = read(mineru_run_path)
    docling_run = read(docling_run_path)
    if manifest.get("item_count") != 40 or manifest.get("axis_counts") != {
        "table": 20,
        "reading_order": 20,
    }:
        raise ValueError("expected frozen structure40 manifest")
    for item in manifest.get("items", []):
        evidence = item.get("selection_evidence", {})
        if evidence.get("uses_model_prediction") is not False or evidence.get(
            "uses_failure_score"
        ) is not False:
            raise ValueError("structure selection is not prediction/failure blind")
    if int(comparison.get("page_count") or 0) != 70:
        raise ValueError("expected 70-page comparison evidence")
    pages = {str(item["id"]): item for item in comparison.get("pages", [])}
    if len(pages) != 70:
        raise ValueError("comparison page coverage mismatch")

    axes = {
        "table": {
            "quality_field": "table",
            "metric": "page-level TEDS quality (higher is better)",
            "page_ids": [
                str(item["page_id"])
                for item in manifest["items"]
                if item["axis"] == "table"
            ],
        },
        "reading_order": {
            "quality_field": "reading_order",
            "metric": "1 - official reading-order edit distance (higher is better)",
            "page_ids": [
                str(item["page_id"])
                for item in manifest["items"]
                if item["axis"] == "reading_order"
            ],
        },
    }
    axis_reports: dict[str, Any] = {}
    for axis, spec in axes.items():
        rows = []
        mineru_values: list[float] = []
        docling_values: list[float] = []
        wins = {"mineru": 0, "docling": 0, "ties": 0}
        for page_id in spec["page_ids"]:
            if page_id not in pages:
                raise ValueError(f"missing comparison page {page_id}")
            page = pages[page_id]
            mineru = page.get("mineru_quality", {}).get(spec["quality_field"])
            docling = page.get("docling_quality", {}).get(spec["quality_field"])
            if mineru is None or docling is None:
                raise ValueError(f"missing {axis} score for {page_id}")
            mineru = float(mineru)
            docling = float(docling)
            mineru_values.append(mineru)
            docling_values.append(docling)
            if abs(mineru - docling) <= 1e-12:
                winner = "tie"
                wins["ties"] += 1
            elif mineru > docling:
                winner = "mineru"
                wins["mineru"] += 1
            else:
                winner = "docling"
                wins["docling"] += 1
            rows.append(
                {
                    "page_id": page_id,
                    "attributes": page.get("attributes", {}),
                    "mineru_quality": mineru,
                    "docling_quality": docling,
                    "docling_minus_mineru": docling - mineru,
                    "winner": winner,
                }
            )
        axis_reports[axis] = {
            "metric": spec["metric"],
            "same_page_count": len(rows),
            "mineru": summary(mineru_values),
            "docling": summary(docling_values),
            "wins": wins,
            "rows": rows,
        }

    method_runs = []
    for name, run_path, run in (
        ("mineru-3.4.4-hybrid-high", mineru_run_path, mineru_run),
        ("docling-2.114.0-standard-accurate", docling_run_path, docling_run),
    ):
        elapsed = float(run.get("elapsed_seconds") or 0)
        pages_run = 70
        seconds_per_100 = elapsed / pages_run * 100
        method_runs.append(
            {
                "method": name,
                "measured_pages": pages_run,
                "elapsed_seconds": elapsed,
                "seconds_per_100_pages_linear": seconds_per_100,
                "within_strict_100_page_budget": seconds_per_100 < budget_seconds_per_100_pages,
                "source": source(run_path),
            }
        )

    return {
        "schema_version": "falconest-structure-same-page-matrix-1.0",
        "status": "COMPLETED_DEVELOPMENT_SAME_PAGE_MATRIX",
        "created_at": datetime.now(UTC).isoformat(),
        "benchmark": "opendatalab/OmniDocBench v1.7 development split",
        "selection_prediction_blind": True,
        "selection_failure_score_blind": True,
        "same_pages_for_all_methods_per_axis": True,
        "holdout": False,
        "score_eligible": True,
        "full_richtext_score_eligible": False,
        "automatic_framework_promotion": False,
        "budget": {
            "strict_less_than_seconds_per_100_pages": budget_seconds_per_100_pages,
            "projection_is_linear_from_70_measured_pages": True,
        },
        "sources": {
            "manifest": source(manifest_path),
            "official_page_comparison": source(complementarity_path),
        },
        "method_runs": method_runs,
        "axes": axis_reports,
        "claim_boundary": (
            "Scores are official page-level development metrics on the same selected pages. "
            "The table metric may aggregate multiple tables on a page rather than only the "
            "single review crop. Runtime is a linear 100-page projection from preserved 70-page "
            "runs, not a new actual-100 test. This is not holdout or full-richtext evidence."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPLEMENTARITY)
    parser.add_argument("--mineru-run", type=Path, default=DEFAULT_MINERU_RUN)
    parser.add_argument("--docling-run", type=Path, default=DEFAULT_DOCLING_RUN)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    report = build(args.manifest, args.comparison, args.mineru_run, args.docling_run)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "table_pages": report["axes"]["table"]["same_page_count"],
                "reading_order_pages": report["axes"]["reading_order"]["same_page_count"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
