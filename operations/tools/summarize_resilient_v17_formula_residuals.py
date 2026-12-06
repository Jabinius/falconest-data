from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import formula_renderability_risks
from operations.tools.summarize_resilient_v16_formula_residuals import similarity, strict_katex


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def summarize(
    resource_path: Path,
    baseline_validation_path: Path,
    repair_path: Path,
    repaired_validation_path: Path,
    initial_audit_path: Path,
    repaired_audit_path: Path,
    candidates_path: Path,
    *,
    node: str,
) -> dict[str, Any]:
    resource = read_object(resource_path)
    baseline_validation = read_object(baseline_validation_path)
    repair = read_object(repair_path)
    repaired_validation = read_object(repaired_validation_path)
    initial_audit = read_object(initial_audit_path)
    repaired_audit = read_object(repaired_audit_path)
    candidates = read_object(candidates_path)

    rows: list[dict[str, Any]] = []
    katex_inputs: dict[str, str] = {}
    for item in candidates.get("records", []):
        if not isinstance(item, dict):
            continue
        formula_id = str(item.get("formula_id") or "")
        primary = str(item.get("primary_candidate") or "")
        candidate = str(item.get("mfr_candidate") or "")
        katex_inputs[f"{formula_id}:primary"] = primary
        katex_inputs[f"{formula_id}:candidate"] = candidate
        rows.append(
            {
                "formula_id": formula_id,
                "block_id": item.get("block_id"),
                "page": item.get("page"),
                "crop": item.get("crop"),
                "status": item.get("status"),
                "primary_latex": primary,
                "candidate_latex": candidate,
                "primary_structural_risks": formula_renderability_risks(primary),
                "candidate_structural_risks": formula_renderability_risks(candidate),
                "primary_candidate_similarity": similarity(primary, candidate),
                "automatic_selection": False,
                "requires_semantic_adjudication": True,
            }
        )

    katex_version, katex = strict_katex(katex_inputs, node)
    for row in rows:
        formula_id = row["formula_id"]
        row["primary_strict_katex_valid"] = bool(
            katex.get(f"{formula_id}:primary", {}).get("valid")
        )
        row["candidate_strict_katex_valid"] = bool(
            katex.get(f"{formula_id}:candidate", {}).get("valid")
        )
        row["candidate_strict_katex_error"] = katex.get(
            f"{formula_id}:candidate", {}
        ).get("error")

    baseline_metrics = baseline_validation.get("metrics", {})
    repaired_metrics = repaired_validation.get("metrics", {})
    baseline_wall = float(resource.get("runtime", {}).get("wall_seconds") or 0)
    model_load = float(candidates.get("runtime", {}).get("model_load_seconds") or 0)
    specialist_inference = float(candidates.get("elapsed_seconds") or 0)
    repaired_items = [
        item for item in repaired_audit.get("items", []) if isinstance(item, dict)
    ]
    return {
        "schema_version": "falconest-resilient-v17-formula-residual-summary-1.0",
        "status": "DETERMINISTIC_IMPROVEMENT_SPECIALIST_CANDIDATES_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used": False,
        "holdout_used": False,
        "automatic_replacement_of_specialist_candidates": False,
        "deterministic_repair": {
            "selected_display_formula_repairs": int(repair.get("selected_count") or 0),
            "selected_inline_boundary_repairs": int(
                repair.get("inline_delimiter_selected_count") or 0
            ),
            "rejected": int(repair.get("rejected_count") or 0)
            + int(repair.get("inline_delimiter_rejected_count") or 0),
            "selected": repair.get("inline_delimiter_selected", []),
            "baseline_formula_structural_failures": int(
                baseline_metrics.get("formula_structural_failures") or 0
            ),
            "repaired_formula_structural_failures": int(
                repaired_metrics.get("formula_structural_failures") or 0
            ),
            "baseline_katex_failures": int(
                baseline_metrics.get("katex_failures") or 0
            ),
            "repaired_katex_failures": int(repaired_metrics.get("katex_failures") or 0),
            "validation": repaired_validation.get("summary", {}),
        },
        "residuals": {
            "initial_unique": int(initial_audit.get("failure_count") or 0),
            "after_deterministic_unique": int(
                repaired_audit.get("failure_count") or 0
            ),
            "after_deterministic_mapped": int(repaired_audit.get("mapped_count") or 0),
            "remaining_paragraph_boundary_candidates": sum(
                item.get("block_type") == "paragraph" for item in repaired_items
            ),
            "remaining_display_formula_candidates": sum(
                item.get("block_type") == "formula" for item in repaired_items
            ),
            "remaining_pages": sorted({int(item["page"]) for item in repaired_items}),
        },
        "specialist": {
            "framework": candidates.get("framework"),
            "backend": candidates.get("backend"),
            "selection": candidates.get("inputs", {}).get("selection"),
            "expected": int(candidates.get("expected_items") or 0),
            "completed": int(candidates.get("completed_items") or 0),
            "model_load_seconds": model_load,
            "inference_seconds": specialist_inference,
            "peak_vram_bytes": int(
                candidates.get("runtime", {}).get("peak_vram_bytes") or 0
            ),
            "candidate_structure_passed": sum(
                not row["candidate_structural_risks"] for row in rows
            ),
            "candidate_strict_katex_valid": sum(
                row["candidate_strict_katex_valid"] for row in rows
            ),
            "candidate_similarity_ge_0_90": sum(
                row["primary_candidate_similarity"] >= 0.90 for row in rows
            ),
            "candidate_similarity_ge_0_75": sum(
                row["primary_candidate_similarity"] >= 0.75 for row in rows
            ),
            "automatic_selected": 0,
        },
        "budget": {
            "actual100_baseline_wall_seconds": baseline_wall,
            "specialist_observed_seconds": model_load + specialist_inference,
            "baseline_plus_specialist_seconds": baseline_wall
            + model_load
            + specialist_inference,
            "hard_seconds": 1800,
            "within_budget_excluding_unprofiled_repair_export": (
                baseline_wall + model_load + specialist_inference < 1800
            ),
            "repair_export_profiled": False,
        },
        "katex_version": katex_version,
        "items": rows,
        "evidence": {
            "resource_profile": str(resource_path),
            "baseline_validation": str(baseline_validation_path),
            "repair_experiment": str(repair_path),
            "repaired_validation": str(repaired_validation_path),
            "initial_audit": str(initial_audit_path),
            "repaired_audit": str(repaired_audit_path),
            "candidate_report": str(candidates_path),
        },
        "claim_boundary": (
            "Two character-order-preserving delimiter repairs were selected because their "
            "payloads pass pinned strict KaTeX; the repaired output remains review-required. "
            "Three local MFR outputs are independent crop candidates only and were not "
            "written back. The budget sum excludes the deterministic repair export stage, "
            "which was not resource-profiled. No formula semantic Gold or holdout was used."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resource", required=True, type=Path)
    parser.add_argument("--baseline-validation", required=True, type=Path)
    parser.add_argument("--repair", required=True, type=Path)
    parser.add_argument("--repaired-validation", required=True, type=Path)
    parser.add_argument("--initial-audit", required=True, type=Path)
    parser.add_argument("--repaired-audit", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    report = summarize(
        args.resource.resolve(),
        args.baseline_validation.resolve(),
        args.repair.resolve(),
        args.repaired_validation.resolve(),
        args.initial_audit.resolve(),
        args.repaired_audit.resolve(),
        args.candidates.resolve(),
        node=args.node,
    )
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "deterministic_repair": report["deterministic_repair"],
                "residuals": report["residuals"],
                "specialist": report["specialist"],
                "budget": report["budget"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
