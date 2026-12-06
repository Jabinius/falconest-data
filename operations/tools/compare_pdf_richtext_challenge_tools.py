from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fact_summary(report: dict[str, Any], representation: str) -> dict[str, Any]:
    result = report["representations"][representation]
    summary = result["summary"]
    return {
        "total": summary["total"],
        "by_type": summary["by_type"],
        "by_axis": summary["by_axis"],
        "missing_page_segments": result["missing_page_segments"],
    }


def conversion_summary(report: dict[str, Any]) -> dict[str, Any]:
    profile = report["conversion_profile"]
    return {
        "status": profile["status"],
        "expected_documents": profile["expected_documents"],
        "completed_documents": profile["completed_documents"],
        "failed_documents": profile["failed_documents"],
        "elapsed_seconds": profile["elapsed_seconds"],
        "conversion_failures": report.get("conversion_failures") or [],
        "evaluation_errors": report.get("evaluation_errors") or [],
    }


def profile(
    report: dict[str, Any],
    *,
    semantic_elapsed_seconds: float,
    semantic_pages: int,
    budget: float,
) -> dict[str, Any]:
    conversion = conversion_summary(report)
    completed = (
        conversion["completed_documents"] == conversion["expected_documents"]
        and conversion["failed_documents"] == 0
    )
    seconds_per_100 = semantic_elapsed_seconds / semantic_pages * 100
    raw = fact_summary(report, "raw")
    normalized = fact_summary(report, "normalized")
    return {
        "framework": report["conversion_profile"]["framework"],
        "version": report["conversion_profile"]["version"],
        "mode": report["conversion_profile"]["mode"],
        "conversion": conversion,
        "semantic_runtime": {
            "attempted_pages": semantic_pages,
            "elapsed_seconds": semantic_elapsed_seconds,
            "seconds_per_100_pages": seconds_per_100,
            "budget_seconds_per_100_pages": budget,
            "completion_required": True,
            "budget_gate_passed": completed and 0 < seconds_per_100 < budget,
        },
        "raw": raw,
        "normalized": normalized,
        "normalization_loss": report.get("normalization") or {},
        "source_audit_passed": bool(report["source_audit"]["passed"]),
        "claim_boundary": report["claim_boundary"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("opendataloader_fact", type=Path)
    parser.add_argument("opendataloader_experiment", type=Path)
    parser.add_argument("docling_fact", type=Path)
    parser.add_argument("mineru_fact", type=Path)
    parser.add_argument("opendataloader_performance", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    paths = {
        "opendataloader_fact": args.opendataloader_fact.resolve(),
        "opendataloader_experiment": args.opendataloader_experiment.resolve(),
        "docling_fact": args.docling_fact.resolve(),
        "mineru_fact": args.mineru_fact.resolve(),
        "opendataloader_performance": args.opendataloader_performance.resolve(),
    }
    inputs = {name: read_json(path) for name, path in paths.items()}
    fact_reports = [
        inputs["opendataloader_fact"],
        inputs["docling_fact"],
        inputs["mineru_fact"],
    ]
    suite_ids = {report["benchmark"]["suite_id"] for report in fact_reports}
    if suite_ids != {"pdf-richtext-adversarial-v1.1"}:
        raise ValueError(f"fact reports do not share the frozen suite: {suite_ids}")
    if not all(report["source_audit"]["passed"] for report in fact_reports):
        raise ValueError("a fact report failed its source/hash audit")
    fact_totals = {
        report["representations"]["normalized"]["summary"]["total"]["total"]
        for report in fact_reports
    }
    if fact_totals != {720}:
        raise ValueError(f"fact totals are not comparable: {fact_totals}")

    semantic_pages = 17
    budget = float(
        inputs["opendataloader_performance"]["time_budget"]
        ["budget_seconds_per_100_pages"]
    )
    odl_experiment = inputs["opendataloader_experiment"]
    profiles = [
        profile(
            inputs["opendataloader_fact"],
            semantic_elapsed_seconds=float(
                odl_experiment["source_conversion_elapsed_seconds"]
            ),
            semantic_pages=semantic_pages,
            budget=budget,
        ),
        profile(
            inputs["docling_fact"],
            semantic_elapsed_seconds=float(
                inputs["docling_fact"]["conversion_profile"]["elapsed_seconds"]
            ),
            semantic_pages=semantic_pages,
            budget=budget,
        ),
        profile(
            inputs["mineru_fact"],
            semantic_elapsed_seconds=float(
                inputs["mineru_fact"]["conversion_profile"]["elapsed_seconds"]
            ),
            semantic_pages=semantic_pages,
            budget=budget,
        ),
    ]
    mineru = profiles[2]
    mineru["semantic_runtime"].update(
        {
            "measurement_kind": "timeout_lower_bound",
            "unfinished_first_document_pages": 13,
            "lower_bound_seconds_per_100_pages": (
                mineru["semantic_runtime"]["elapsed_seconds"] / 13 * 100
            ),
            "interpretation": (
                "The first 13-page document was still unfinished at timeout; "
                "the second document was never started."
            ),
        }
    )
    profiles[0]["performance_runtime"] = {
        **inputs["opendataloader_performance"]["time_budget"],
        **inputs["opendataloader_performance"]["summary"],
        "status": inputs["opendataloader_performance"]["status"],
        "claim_boundary": inputs["opendataloader_performance"][
            "claim_boundary"
        ],
    }

    capability_types = sorted(
        profiles[0]["normalized"]["by_type"].keys()
    )
    capability_matrix = []
    for name in capability_types:
        capability_matrix.append(
            {
                "fact_type": name,
                "tools": {
                    item["framework"]: item["normalized"]["by_type"][name]
                    for item in profiles
                },
            }
        )

    best = profiles[0]
    best_total = best["normalized"]["total"]
    report = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "benchmark": {
            "suite_id": "pdf-richtext-adversarial-v1.1",
            "documents": 2,
            "pages": semantic_pages,
            "fact_checks": 720,
            "same_source_and_gold_for_all_tools": True,
            "holdout": False,
            "public_benchmark": False,
        },
        "claim_boundary": (
            "Development-only exact fact comparison. Missing pages fail closed. "
            "This is not a public ranking and does not prove real-world 100% "
            "conversion. The separate 400-page profile measures continuity and "
            "runtime only, not full semantic accuracy."
        ),
        "time_budget": {
            "requirement": "strictly less than 30 minutes per 100 pages",
            "budget_seconds_per_100_pages": budget,
            "conversion_completion_is_mandatory": True,
        },
        "profiles": profiles,
        "capability_matrix": capability_matrix,
        "current_best_complete_profile": {
            "framework": best["framework"],
            "version": best["version"],
            "mode": best["mode"],
            "normalized_passed": best_total["passed"],
            "normalized_total": best_total["total"],
            "normalized_fact_check_rate": best_total["fact_check_rate"],
            "perfect_conversion_achieved": best_total["failed"] == 0,
        },
        "observed_gaps": [
            {
                "fact_type": name,
                **best["normalized"]["by_type"][name],
            }
            for name in capability_types
            if best["normalized"]["by_type"][name]["failed"] > 0
        ],
        "improvement_targets": [
            "logical RTL reconstruction for Hebrew and Arabic",
            "semantic formula reconstruction instead of visible plain text only",
            "clickable link target preservation",
            "bold/italic/underline and span-level style preservation",
            "AcroForm field extraction and binding to reading order",
            "hidden/transparent/white-on-white text filtering without losing visible text",
            "reading-order reconstruction across mixed scripts, forms, and marginalia",
        ],
        "inputs": {
            name: {"path": str(path), "sha256": sha256(path)}
            for name, path in paths.items()
        },
    }
    args.output = args.output.resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite {args.output}")
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "profiles": len(profiles),
                "best": report["current_best_complete_profile"],
                "output": str(args.output),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
