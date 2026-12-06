"""Summarize the per-page native-first/OCR-fallback public-gap experiment."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _metric(report: dict[str, Any], *keys: str) -> Any:
    value: Any = report.get("official_metrics") or {}
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def build_report(
    run_root: Path,
    pdf_root: Path,
    official_report: Path,
) -> dict[str, Any]:
    pdfs = sorted(pdf_root.glob("*.pdf"))
    pages: list[dict[str, Any]] = []
    route_totals = {"native_pdf_layout": 0, "rapidocr_cpu": 0}
    route_reason_totals: dict[str, int] = {}
    total_elapsed = 0.0
    total_blocks = 0
    replacement_characters = 0
    validation_failures = 0
    validation_warnings = 0
    for index, pdf in enumerate(pdfs, 1):
        run_dir = run_root / f"gap-{index:02d}"
        run = _read(run_dir / "run.json")
        raw = _read(run_dir / "raw" / "_falconest_native_ocr_hybrid_pages.json")
        document = _read(run_dir / "document.json")
        validation = _read(run_dir / "validation" / "report.json")
        routes = dict(raw.get("route_counts") or {})
        for route in route_totals:
            route_totals[route] += int(routes.get(route) or 0)
        reasons = dict(raw.get("route_reason_counts") or {})
        if not reasons:
            for page in raw.get("hybrid_pdf_pages") or []:
                if isinstance(page, dict) and page.get("route_reason"):
                    reason = str(page["route_reason"])
                    reasons[reason] = reasons.get(reason, 0) + 1
        for reason, count in reasons.items():
            route_reason_totals[str(reason)] = route_reason_totals.get(str(reason), 0) + int(count or 0)
        text = (run_dir / "document.md").read_text(encoding="utf-8", errors="strict")
        replacement = text.count("\ufffd")
        summary = validation.get("summary") or {}
        validation_failures += int(summary.get("fail") or 0)
        validation_warnings += int(summary.get("warn") or 0)
        elapsed = float(run.get("elapsed_seconds") or 0.0)
        total_elapsed += elapsed
        total_blocks += len(document.get("blocks") or [])
        replacement_characters += replacement
        pages.append(
            {
                "run_id": run.get("run_id"),
                "source": str(pdf),
                "status": run.get("status"),
                "elapsed_seconds": elapsed,
                "route_counts": routes,
                "blocks": len(document.get("blocks") or []),
                "replacement_characters": replacement,
                "validation": summary,
            }
        )
    official = _read(official_report)
    page_count = len(pdfs)
    return {
        "schema_version": "falconest-native-ocr-hybrid-public-gap-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "COMPLETED_CANDIDATE_ONLY",
        "framework": "native-ocr-hybrid",
        "version": "1.0.0",
        "mode": "native-first-cpu-ocr-fallback",
        "input_modality": "raster_wrapped_single_page_pdf",
        "pages": page_count,
        "documents": page_count,
        "pages_completed": sum(1 for page in pages if page["status"] in {"COMPLETED", "NEEDS_REVIEW"}),
        "route_totals": route_totals,
        "route_reason_totals": route_reason_totals,
        "native_route_rate": route_totals["native_pdf_layout"] / max(page_count, 1),
        "ocr_fallback_rate": route_totals["rapidocr_cpu"] / max(page_count, 1),
        "blocks": total_blocks,
        "replacement_characters": replacement_characters,
        "validation_failures": validation_failures,
        "validation_warnings": validation_warnings,
        "elapsed_seconds": total_elapsed,
        "seconds_per_100_pages": total_elapsed / max(page_count, 1) * 100.0,
        "official_evaluation": {
            "status": official.get("status"),
            "prediction_inventory": official.get("prediction_inventory"),
            "text_block_edit_dist": _metric(
                official, "text_block", "all", "Edit_dist", "ALL_page_avg"
            ),
            "reading_order_edit_dist": _metric(
                official, "reading_order", "all", "Edit_dist", "ALL_page_avg"
            ),
            "display_formula_cdm": _metric(official, "display_formula", "all", "CDM", "all"),
            "table_teds": _metric(official, "table", "all", "TEDS", "all"),
            "table_teds_structure_only": _metric(
                official, "table", "all", "TEDS_structure_only", "all"
            ),
            "evaluator_seconds": (official.get("evaluator") or {}).get("elapsed_seconds"),
            "report": str(official_report),
        },
        "per_page": pages,
        "score_eligible": False,
        "claim_boundary": (
            "This is a candidate-only diagnosis on 23 raster-wrapped public gap pages. "
            "The official metrics are comparable diagnostics, not a native-PDF or universal "
            "100% accuracy claim; image semantics, visual equivalence and unseen holdout remain unscored."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--pdf-root", type=Path, required=True)
    parser.add_argument("--official-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_report(
        args.run_root.resolve(), args.pdf_root.resolve(), args.official_report.resolve()
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
