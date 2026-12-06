from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def coverage_stats(validation: dict[str, Any]) -> dict[str, Any]:
    anchors = [
        item
        for item in validation.get("semantic_risk_probe", {}).get("page_anchors", [])
        if isinstance(item, dict)
        and isinstance(item.get("native_token_recall"), (int, float))
    ]
    recalls = [float(item["native_token_recall"]) for item in anchors]
    worst = min(anchors, key=lambda item: float(item["native_token_recall"]))
    return {
        "pages": len(recalls),
        "mean_native_token_recall": mean(recalls),
        "minimum_native_token_recall": float(worst["native_token_recall"]),
        "minimum_page": int(worst["page"]),
        "pages_below_0_80": sum(value < 0.8 for value in recalls),
        "pages_below_0_90": sum(value < 0.9 for value in recalls),
    }


def summarize(
    run_dir: Path,
    resource_path: Path,
    baseline_resource_path: Path,
    baseline_run_dir: Path,
    audit_path: Path,
) -> dict[str, Any]:
    run = read_object(run_dir / "run.json")
    document = read_object(run_dir / "document.json")
    route = read_object(run_dir / "raw" / "conversion-route.json")
    validation = read_object(run_dir / "validation" / "report.json")
    resource = read_object(resource_path)
    baseline_resource = read_object(baseline_resource_path)
    baseline_validation = read_object(baseline_run_dir / "validation" / "report.json")
    audit = read_object(audit_path)

    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    represented_pages = sorted(
        {
            int(item["page"])
            for item in blocks
            if isinstance(item.get("page"), int) and int(item["page"]) > 0
        }
    )
    block_types: dict[str, int] = {}
    for block in blocks:
        name = str(block.get("type") or "unknown")
        block_types[name] = block_types.get(name, 0) + 1

    current_wall = float(resource.get("runtime", {}).get("wall_seconds") or 0)
    baseline_wall = float(
        baseline_resource.get("runtime", {}).get("wall_seconds") or 0
    )
    current_metrics = validation.get("metrics", {})
    baseline_metrics = baseline_validation.get("metrics", {})
    residual_items = [
        item for item in audit.get("items", []) if isinstance(item, dict)
    ]
    paragraph_residuals = [
        item for item in residual_items if item.get("block_type") == "paragraph"
    ]
    display_residuals = [
        item for item in residual_items if item.get("block_type") == "formula"
    ]
    output_files = (
        run_dir / "document.json",
        run_dir / "document.md",
        run_dir / "document.html",
        run_dir / "document.txt",
    )
    replacement_characters = sum(
        path.read_text(encoding="utf-8", errors="strict").count("\ufffd")
        for path in output_files
    )

    return {
        "schema_version": "falconest-resilient-v17-actual100-summary-1.0",
        "status": "ACTUAL100_TIME_GATE_PASSED_QUALITY_NOT_ACCEPTED",
        "created_at": datetime.now(UTC).isoformat(),
        "framework": run.get("framework"),
        "version": run.get("version"),
        "mode": run.get("mode"),
        "source_sha256": run.get("source_sha256"),
        "offline": bool(run.get("offline")),
        "gold_used_at_runtime": bool(route.get("gold_used")),
        "holdout_used": False,
        "promoted": False,
        "runtime": {
            "wall_seconds": current_wall,
            "adapter_seconds": float(run.get("elapsed_seconds") or 0),
            "hard_budget_seconds": 1800,
            "within_budget": current_wall < 1800,
            "budget_margin_seconds": 1800 - current_wall,
            "baseline_v16_wall_seconds": baseline_wall,
            "speedup_over_v16": baseline_wall / current_wall,
        },
        "resources": {
            "ram_peak_delta_bytes": resource.get("memory", {}).get(
                "peak_delta_bytes"
            ),
            "gpu": resource.get("gpu", []),
            "disk_final_bytes": resource.get("disk", {}).get(
                "final_run_directory_bytes"
            ),
            "sampling_scope": resource.get("sampling", {}).get("scope"),
        },
        "completeness": {
            "pages": int(document.get("source", {}).get("page_count") or 0),
            "represented_pages": len(represented_pages),
            "facsimile_pages": len(document.get("facsimile", {}).get("pages", [])),
            "blocks": len(blocks),
            "block_types": block_types,
            "replacement_characters": replacement_characters,
            "validation": validation.get("summary", {}),
        },
        "routing": {
            "selected": route.get("selected"),
            "primary": route.get("primary"),
            "adaptive_docling_selected": bool(
                route.get("adaptive_docling_selected")
            ),
            "risk_pages": route.get("region_risk_pages", []),
            "risk_page_count": len(route.get("region_risk_pages", [])),
            "page_fusion_pages": route.get("page_fusion_pages", []),
            "page_fusion_count": len(route.get("page_fusion_pages", [])),
            "page_fusion_completed": bool(route.get("page_fusion_completed")),
            "unfused_pages": sorted(
                set(range(1, int(document.get("source", {}).get("page_count") or 0) + 1))
                - {int(page) for page in route.get("page_fusion_pages", [])}
            ),
            "gold_used": bool(route.get("gold_used")),
            "finding": (
                "The formula-heavy document triggered whole-page Paddle fusion on nearly "
                "every page. The route passed the time gate but is not sparse region routing."
            ),
        },
        "quality_probes": {
            "formula_count": int(current_metrics.get("formula_count") or 0),
            "formula_block_count": int(
                current_metrics.get("formula_block_count") or 0
            ),
            "formula_structural_failures": int(
                current_metrics.get("formula_structural_failures") or 0
            ),
            "katex_failures": int(current_metrics.get("katex_failures") or 0),
            "katex_pass_rate": float(current_metrics.get("katex_pass_rate") or 0),
            "images": int(current_metrics.get("image_count") or 0),
            "image_description_coverage": float(
                current_metrics.get("image_description_coverage") or 0
            ),
            "tables": int(current_metrics.get("table_count") or 0),
            "table_structure_coverage": float(
                current_metrics.get("table_structure_coverage") or 0
            ),
            "natural_language_review_rate": float(
                current_metrics.get("natural_language_review_rate") or 0
            ),
            "native_text_coverage": coverage_stats(validation),
        },
        "baseline_comparison": {
            "v16_formula_structural_failures": int(
                baseline_metrics.get("formula_structural_failures") or 0
            ),
            "v17_formula_structural_failures": int(
                current_metrics.get("formula_structural_failures") or 0
            ),
            "v16_katex_failures": int(baseline_metrics.get("katex_failures") or 0),
            "v17_katex_failures": int(current_metrics.get("katex_failures") or 0),
            "v16_native_text_coverage": coverage_stats(baseline_validation),
            "v17_native_text_coverage": coverage_stats(validation),
            "interpretation": (
                "v1.7 is much faster and improves formula renderability, while its mean "
                "native-text anchor recall is lower. This is a measured trade-off, not a "
                "quality win without Gold adjudication."
            ),
        },
        "residual_formula_regions": {
            "unique_failures": int(audit.get("failure_count") or 0),
            "mapped": int(audit.get("mapped_count") or 0),
            "paragraph_boundary_candidates": len(paragraph_residuals),
            "display_formula_recognition_candidates": len(display_residuals),
            "pages": sorted({int(item["page"]) for item in residual_items}),
            "crops": [str(item.get("crop") or "") for item in residual_items],
            "gold_used": bool(audit.get("gold_used")),
        },
        "evidence": {
            "run_dir": str(run_dir),
            "resource_profile": str(resource_path),
            "baseline_resource_profile": str(baseline_resource_path),
            "formula_residual_audit": str(audit_path),
        },
        "claim_boundary": (
            "This is an actual 100-page Windows development run with a strict 1800-second "
            "external timeout. It proves observed time, artifacts, page representation and "
            "encoding on one formula-heavy document. Native PDF text is only a coverage "
            "anchor, formulas were checked for syntax/renderability rather than semantic "
            "equivalence, image descriptions are absent, and no frozen holdout or human Gold "
            "was scored. The candidate is therefore not promoted."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--resource", required=True, type=Path)
    parser.add_argument("--baseline-resource", required=True, type=Path)
    parser.add_argument("--baseline-run-dir", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = summarize(
        args.run_dir.resolve(),
        args.resource.resolve(),
        args.baseline_resource.resolve(),
        args.baseline_run_dir.resolve(),
        args.audit.resolve(),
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
                "runtime": report["runtime"],
                "completeness": report["completeness"],
                "routing": report["routing"],
                "quality_probes": report["quality_probes"],
                "residual_formula_regions": report["residual_formula_regions"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
