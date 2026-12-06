from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def first_result(report: dict[str, Any]) -> dict[str, Any]:
    values = report.get("results", [])
    if not values or not isinstance(values[0], dict):
        raise ValueError("Evaluation report has no result")
    return values[0]


def metrics(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "represented_pages": int(result.get("represented_pages") or 0),
        "seconds": float(result.get("end_to_end_seconds") or 0),
        "scan_strict_recall": float(
            result.get("scan_text", {}).get("strict_span_recall") or 0
        ),
        "scan_fuzzy_90_recall": float(
            result.get("scan_text", {}).get("fuzzy_90_span_recall") or 0
        ),
        "native_strict_anchor_recall": float(
            result.get("native_text_coverage", {}).get("strict_anchor_recall") or 0
        ),
        "native_fuzzy_90_anchor_recall": float(
            result.get("native_text_coverage", {}).get("fuzzy_90_anchor_recall") or 0
        ),
        "route_selected": str(result.get("routing", {}).get("selected") or ""),
        "exact_page_classification": bool(
            result.get("routing", {}).get("exact_page_classification")
        ),
        "page_fusion_completed": bool(
            result.get("routing", {}).get("page_fusion_completed")
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--docling-only", required=True, type=Path)
    parser.add_argument("--integrated", required=True, type=Path)
    parser.add_argument("--blocked-route", required=True, type=Path)
    parser.add_argument("--service-failure-route", required=True, type=Path)
    parser.add_argument("--integrated-route", required=True, type=Path)
    parser.add_argument("--integrated-validation", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    baseline_report = read_object(args.baseline.resolve())
    baseline_result = next(
        item
        for item in baseline_report.get("results", [])
        if isinstance(item, dict) and item.get("routing", {}).get("page_fusion_completed")
    )
    docling_only = first_result(read_object(args.docling_only.resolve()))
    integrated = first_result(read_object(args.integrated.resolve()))
    blocked_route = read_object(args.blocked_route.resolve())
    service_failure_route = read_object(args.service_failure_route.resolve())
    integrated_route = read_object(args.integrated_route.resolve())
    validation = read_object(args.integrated_validation.resolve())
    baseline_metrics = metrics(baseline_result)
    docling_metrics = metrics(docling_only)
    integrated_metrics = metrics(integrated)
    hard_seconds = 20 * 18
    projected_100 = integrated_metrics["seconds"] * 5
    report = {
        "schema_version": "falconest-resilient-v17-adaptive-mixed20-summary-1.0",
        "status": "DEVELOPMENT_IMPROVEMENT_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used_at_runtime": False,
        "development_gold_used_for_evaluation": True,
        "holdout_used": False,
        "sample": {
            "pages": 20,
            "native_pages": 10,
            "scan_pages": 10,
            "pattern": "odd native pages, even XFUND scan pages",
        },
        "attempts": [
            {
                "id": "docling-only-counterexample",
                "status": "QUALITY_FAILED",
                **docling_metrics,
                "failure": "scan strict and fuzzy recall were both zero",
            },
            {
                "id": "fallback-requested-but-old-guard-blocked",
                "status": "INTEGRATION_BUG",
                "specialist_requested": bool(
                    blocked_route.get("scan_specialist_requested")
                ),
                "specialist_completed": bool(
                    blocked_route.get("scan_specialist_completed")
                ),
                "failed_pages": blocked_route.get("docling_failed_pages", []),
            },
            {
                "id": "fallback-service-unavailable",
                "status": "SERVICE_FAILURE_RETAINED_IN_EVIDENCE",
                "specialist_requested": bool(
                    service_failure_route.get("scan_specialist_requested")
                ),
                "specialist_completed": bool(
                    service_failure_route.get("scan_specialist_completed")
                ),
                "error": service_failure_route.get("scan_specialist_error"),
            },
            {
                "id": "service-restored-integrated-run",
                "status": "COMPLETED_DEVELOPMENT_ONLY",
                **integrated_metrics,
                "docling_failed_pages": integrated_route.get(
                    "docling_failed_pages", []
                ),
                "specialist_budget": integrated_route.get(
                    "docling_failure_specialist_budget", {}
                ),
                "validation": validation.get("summary", {}),
                "blocks": int(validation.get("metrics", {}).get("block_count") or 0),
            },
        ],
        "comparison": {
            "resilient_v14_paddle_page_fusion": baseline_metrics,
            "resilient_v17_docling_failure_closed_fusion": integrated_metrics,
            "delta_scan_strict_percentage_points": 100
            * (
                integrated_metrics["scan_strict_recall"]
                - baseline_metrics["scan_strict_recall"]
            ),
            "delta_scan_fuzzy_90_percentage_points": 100
            * (
                integrated_metrics["scan_fuzzy_90_recall"]
                - baseline_metrics["scan_fuzzy_90_recall"]
            ),
            "delta_native_strict_percentage_points": 100
            * (
                integrated_metrics["native_strict_anchor_recall"]
                - baseline_metrics["native_strict_anchor_recall"]
            ),
            "elapsed_multiplier": integrated_metrics["seconds"]
            / baseline_metrics["seconds"],
        },
        "budget": {
            "actual_20_page_seconds": integrated_metrics["seconds"],
            "hard_20_page_seconds": hard_seconds,
            "actual_20_page_within_budget": integrated_metrics["seconds"]
            < hard_seconds,
            "linear_projection_100_page_seconds": projected_100,
            "hard_100_page_seconds": 1800,
            "projection_within_budget": projected_100 < 1800,
            "actual_100_page_run": False,
        },
        "automatic_promotion": False,
        "claim_boundary": (
            "The successful result is a 20-page development experiment. Its 100-page "
            "number is a linear projection, not an actual run. XFUND annotations score text "
            "coverage only and do not prove complete rich-text, table, image, formula or "
            "reading-order fidelity. Failed attempts remain part of the evidence."
        ),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"status": report["status"], **report["comparison"], **report["budget"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
