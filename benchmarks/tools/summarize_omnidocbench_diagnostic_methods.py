from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def scorecard(report: dict[str, Any]) -> dict[str, float | None]:
    summary = report.get("official_summary") or {}
    notebook = summary.get("notebook_metric_summary") or {}
    metrics = notebook.get("metrics") or {}

    def value(name: str, field: str) -> float | None:
        metric = metrics.get(name) or {}
        item = metric.get(field)
        return float(item) if isinstance(item, (int, float)) else None

    overall = notebook.get("overall_notebook")
    return {
        "overall_notebook": (
            float(overall) if isinstance(overall, (int, float)) else None
        ),
        "text_edit_distance": value("text_block_Edit_dist", "raw"),
        "formula_cdm_percent": value(
            "display_formula_CDM", "notebook_value"
        ),
        "table_teds_percent": value("table_TEDS", "notebook_value"),
        "table_structure_teds_percent": value(
            "table_TEDS_structure_only", "notebook_value"
        ),
        "reading_order_edit_distance": value(
            "reading_order_Edit_dist", "raw"
        ),
    }


def delta(
    candidate: dict[str, float | None],
    baseline: dict[str, float | None],
) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    for name in candidate:
        left = candidate[name]
        right = baseline.get(name)
        result[name] = (
            left - right
            if isinstance(left, float) and isinstance(right, float)
            else None
        )
    return result


def elapsed_seconds(run: dict[str, Any]) -> float | None:
    value = run.get("elapsed_seconds")
    if isinstance(value, (int, float)):
        return float(value)
    started = run.get("started_at")
    finished = run.get("finished_at")
    if isinstance(started, str) and isinstance(finished, str):
        return (
            datetime.fromisoformat(finished)
            - datetime.fromisoformat(started)
        ).total_seconds()
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mineru-report", type=Path, required=True)
    parser.add_argument("--docling-report", type=Path, required=True)
    parser.add_argument("--docling-run", type=Path, required=True)
    parser.add_argument("--opendataloader-report", type=Path, required=True)
    parser.add_argument("--opendataloader-run", type=Path, required=True)
    parser.add_argument("--paddle-run", type=Path, required=True)
    parser.add_argument("--case-manifest", type=Path, required=True)
    parser.add_argument("--failure-analysis", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = {
        "mineru": read_json(args.mineru_report),
        "docling": read_json(args.docling_report),
        "opendataloader_pdf": read_json(args.opendataloader_report),
    }
    cards = {name: scorecard(report) for name, report in reports.items()}
    docling_run = read_json(args.docling_run)
    opendataloader_run = read_json(args.opendataloader_run)
    paddle_run = read_json(args.paddle_run)
    methods = {
        "mineru": {
            "status": "COMPLETED_EXISTING_DEV70_SELECTION",
            "conversion_seconds": None,
            "timing_comparable": False,
            "scorecard": cards["mineru"],
        },
        "docling": {
            "status": docling_run.get("status"),
            "conversion_seconds": elapsed_seconds(docling_run),
            "timing_comparable": True,
            "scorecard": cards["docling"],
        },
        "opendataloader_pdf": {
            "status": opendataloader_run.get("status"),
            "conversion_seconds": elapsed_seconds(opendataloader_run),
            "timing_comparable": True,
            "scorecard": cards["opendataloader_pdf"],
            "interpretation": (
                "The local-fast profile emitted one facsimile image block per "
                "page and no editable semantic text on this scanned subset."
            ),
        },
        "paddleocr_vl": {
            "status": paddle_run.get("status"),
            "conversion_seconds": elapsed_seconds(paddle_run),
            "timing_comparable": True,
            "scorecard": None,
            "completed_pages": 0,
            "page_checkpoints": 0,
            "interpretation": (
                "The native PaddleOCR-VL 1.5 backend was stopped after the "
                "outer 1200-second limit. It retained no page-level output."
            ),
        },
    }
    completed = {
        name: method
        for name, method in methods.items()
        if isinstance(method.get("scorecard"), dict)
    }
    leader = max(
        completed,
        key=lambda name: float(
            completed[name]["scorecard"]["overall_notebook"] or 0
        ),
    )
    report = {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_DIAGNOSTIC_COMPARISON",
        "case": "omnidocbench-dev-worst-8p-20260803",
        "page_count": 8,
        "selection": {
            "post_hoc_from_dev_gold": True,
            "score_eligible": False,
            "holdout": False,
            "case_manifest": str(args.case_manifest.resolve()),
            "failure_analysis": str(args.failure_analysis.resolve()),
        },
        "methods": methods,
        "development_subset_leader": leader,
        "docling_minus_mineru": delta(cards["docling"], cards["mineru"]),
        "routing_implication": (
            "Docling is a useful candidate on MinerU-weak note/table pages, "
            "but a deployable router must predict that choice without Gold. "
            "The observed subset delta is an upper-bound clue, not a policy."
        ),
        "security": {
            "official_evaluator_network": "none",
            "prediction_mount": "read-only",
            "ground_truth_mount": "read-only",
            "container_digest_pinned": True,
        },
        "claim_boundary": (
            "All eight pages were selected after inspecting official "
            "development metrics. These scores diagnose method differences "
            "only; they cannot estimate future accuracy or support promotion."
        ),
        "created_at": datetime.now(UTC).isoformat(),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
