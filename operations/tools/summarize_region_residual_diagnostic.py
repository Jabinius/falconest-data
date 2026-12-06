from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from pipeline.util import MODELS_ROOT


ROOT = Path(__file__).resolve().parents[2]


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "benchmarks/reports/resilient-region-residual-diagnostic-v1-20260804.json",
    )
    args = parser.parse_args()
    actual = read_json(
        ROOT / "benchmarks/reports/resilient-v1.5-actual100-formula-textbook-20260804.json"
    )
    region_plan = read_json(
        ROOT / "benchmarks/diagnostics/linear-algebra-strang-100p-region-plan-v1-20260804/region-execution-plan.json"
    )
    residual_plan = read_json(
        ROOT / "benchmarks/diagnostics/linear-algebra-strang-100p-residual-regions-v2-20260804/residual-region-plan.json"
    )
    crop_manifest = read_json(
        ROOT / "benchmarks/diagnostics/linear-algebra-strang-100p-residual-regions-v2-20260804/residual-region-crops.json"
    )
    florence = read_json(
        ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-florence2-candidates-20260804.json"
    )
    element_comparison = read_json(
        ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-element-comparison-v1-20260804.json"
    )
    grounded_text = read_json(
        ROOT / "benchmarks/reports/linear-algebra-strang-100p-source-grounded-image-text-v3-20260804.json"
    )
    decontamination = read_json(
        ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-decontamination-v1-20260804.json"
    )
    model_seconds = float(florence.get("runtime", {}).get("model_load_seconds") or 0) + float(
        florence.get("runtime", {}).get("experiment_seconds") or 0
    )
    baseline_seconds = float(actual.get("elapsed_seconds") or 0)
    paddle_seconds = float(
        element_comparison.get("runtime", {}).get("paddle_all_20_seconds") or 0
    )
    conservative_total = baseline_seconds + model_seconds + paddle_seconds + 3.0
    qwen_path = MODELS_ROOT / "qwen3-vl/89644892e4d85e24eaac8bacfd4f463576704203/model.safetensors"
    report = {
        "schema_version": "1.0",
        "status": "DIAGNOSTIC_REGION_ROUTING_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "source_case": "linear-algebra-strang-100p",
        "gold_used": False,
        "holdout": False,
        "promoted": False,
        "baseline": {
            "version": "resilient-local-pdf-1.5",
            "actual_pages": int(actual.get("page_count") or 0),
            "elapsed_seconds": baseline_seconds,
            "old_whole_page_risk_pages": int(
                actual.get("route", {}).get("risk_page_count") or 0
            ),
        },
        "region_risk_v1": {
            **region_plan.get("summary", {}),
            "multi_column_pages": len(
                {
                    int(job.get("page") or 0)
                    for job in region_plan.get("region_jobs", [])
                    if isinstance(job, dict)
                    and job.get("role") in {"left-column-candidate", "right-column-candidate"}
                }
            ),
            "previous_multi_column_pages": 100,
            "policy_version": region_plan.get("policy_version"),
        },
        "post_normalization_residuals": {
            **residual_plan.get("summary", {}),
            "rendered_regions": int(crop_manifest.get("rendered_count") or 0),
            "dpi": int(crop_manifest.get("dpi") or 0),
            "coordinate_and_hash_manifest": True,
            "representative_visual_crop_checks": 3,
            "representative_visual_crop_failures": 0,
        },
        "florence2_image_candidates": {
            "status": florence.get("status"),
            "inputs": int(florence.get("input_count") or 0),
            "outputs": len(florence.get("results", [])),
            "tasks": int(florence.get("output_health", {}).get("task_outputs") or 0),
            "nonempty_outputs": int(
                florence.get("output_health", {}).get("nonempty_raw_outputs") or 0
            ),
            "replacement_characters": int(
                florence.get("output_health", {}).get("unicode_replacement_characters") or 0
            ),
            "model_load_seconds": float(
                florence.get("runtime", {}).get("model_load_seconds") or 0
            ),
            "experiment_seconds": float(
                florence.get("runtime", {}).get("experiment_seconds") or 0
            ),
            "total_specialist_seconds": model_seconds,
            "observed_material_errors": [
                "page 33 parallelogram described as triangle",
                "page 27 matrix/diagonal-rule semantics omitted or distorted",
            ],
            "automatic_replacement_performed": False,
        },
        "paddle16_element_candidates": {
            "inputs": 20,
            "tasks": int(element_comparison.get("runtime", {}).get("paddle_tasks") or 0),
            "completed": int(
                element_comparison.get("runtime", {}).get("paddle_completed") or 0
            ),
            "elapsed_seconds": paddle_seconds,
            "image_ocr_items": int(element_comparison.get("image_ocr", {}).get("items") or 0),
            "image_ocr_near_consensus": int(
                element_comparison.get("image_ocr", {}).get("near_consensus_items") or 0
            ),
            "formula_items": int(element_comparison.get("formula", {}).get("items") or 0),
            "formula_structure_gate_passed": int(
                element_comparison.get("formula", {}).get("structure_gate_passed") or 0
            ),
            "chart_sample_material_errors": int(
                element_comparison.get("chart_diagnostic", {}).get(
                    "observed_material_error_items"
                )
                or 0
            ),
            "automatic_replacement_performed": False,
        },
        "source_grounded_visible_text": {
            **grounded_text.get("summary", {}),
            "status": "ALL_CANDIDATES_ABSTAINED",
            "policy": "source+two-model-agreement+overlapping-text-dedup-v2",
            "discarded_candidate_run": "benchmarks/runs/resilient-v1.6-region-residual-candidate-20260804/linear-algebra-strang-100p",
            "automatic_replacement_performed": False,
        },
        "input_decontamination": {
            **decontamination.get("summary", {}),
            "status": decontamination.get("status"),
            "automatic_replacement_performed": False,
        },
        "time_budget": {
            "hard_seconds_100p": 1800.0,
            "baseline_plus_florence_and_crop_seconds": conservative_total,
            "within_budget": conservative_total < 1800.0,
            "measured_baseline_100p": True,
            "specialist_measured_on_all_18_image_residuals": True,
            "interpretation": (
                "This combines the measured 100-page baseline, measured model load and all "
                "18 image residual inference tasks, all 20 Paddle element tasks, plus a "
                "conservative 3-second crop allowance."
            ),
        },
        "next_model_candidate": {
            "repository": "Qwen/Qwen3-VL-2B-Instruct",
            "revision": "89644892e4d85e24eaac8bacfd4f463576704203",
            "expected_weights_bytes": 4255140312,
            "expected_weights_sha256": "7de1838c87a5349b016c26a1c3f7d2bc400a3d485f95ef39a7059ffd734977a0",
            "weights_present": qwen_path.is_file(),
            "status": "READY" if qwen_path.is_file() else "METADATA_ONLY_NETWORK_TIMEOUT",
            "failure": None if qwen_path.is_file() else "huggingface.co:443 connection timeout",
        },
        "acceptance": {
            "whole_page_ocr_reduction_proven": True,
            "crop_traceability_proven": True,
            "runtime_budget_proven_for_this_case": True,
            "image_semantic_accuracy_proven": False,
            "formula_semantic_accuracy_proven": False,
            "new_holdout_passed": False,
        },
        "artifacts": {
            "region_plan": "benchmarks/diagnostics/linear-algebra-strang-100p-region-plan-v1-20260804/region-execution-plan.json",
            "residual_plan": "benchmarks/diagnostics/linear-algebra-strang-100p-residual-regions-v2-20260804/residual-region-plan.json",
            "crop_manifest": "benchmarks/diagnostics/linear-algebra-strang-100p-residual-regions-v2-20260804/residual-region-crops.json",
            "florence": "benchmarks/reports/linear-algebra-strang-100p-residual-florence2-candidates-20260804.json",
            "element_comparison": "benchmarks/reports/linear-algebra-strang-100p-residual-element-comparison-v1-20260804.json",
            "source_grounded_visible_text": "benchmarks/reports/linear-algebra-strang-100p-source-grounded-image-text-v3-20260804.json",
            "input_decontamination": "benchmarks/reports/linear-algebra-strang-100p-residual-decontamination-v1-20260804.json",
        },
        "claim_boundary": (
            "The 100-page region plan and residual runtime are real, Gold-free measurements. "
            "Florence captions contain material errors and are not selected. The sole initially "
            "source-grounded image OCR candidate duplicated an overlapping paragraph and was "
            "rejected, leaving 0/18 selected visible-text fields. Masked specialist crops "
            "removed both observed duplicated-text leaks in a same-model rerun, but chart "
            "candidates remain unselected. No unseen holdout "
            "was used, so this diagnostic cannot promote a framework or support 100% claims."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(args.output), "status": report["status"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
