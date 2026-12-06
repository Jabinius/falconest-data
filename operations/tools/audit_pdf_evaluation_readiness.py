"""Build a fail-closed readiness snapshot for the PDF rich-text program.

This audit deliberately combines sample coverage, comparable tool reports,
resource gates, Human Gold readiness and the latest development diagnostic. It
does not score a model and never upgrades proxy/development evidence to Gold.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def report_or_empty(path: Path) -> dict[str, Any]:
    return read_json(path) if path.is_file() else {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
    )
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    reports = root / "benchmarks" / "reports"

    paths = {
        "coverage": reports / "pdf-evaluation-coverage-v2-20260804.json",
        "sample_gap_queue": reports
        / "pdf-public-sample-gap-acquisition-20260807.json",
        "sample_gap_acquired": reports
        / "pdf-public-sample-gap-acquired-20260807.json",
        "sample_gap_opendataloader_official": reports
        / "pdf-public-sample-gap-opendataloader-official-20260807.json",
        "sample_gap_opendataloader_output_audit": reports
        / "pdf-public-sample-gap-opendataloader-output-audit-20260807.json",
        "sample_gap_direct_ocr": reports
        / "pdf-public-sample-gap-direct-ocr-20260807.json",
        "sample_gap_rapidocr_run": root
        / "benchmarks"
        / "runs"
        / "public-sample-gap-rapidocr-v2-20260807"
        / "run.json",
        "sample_gap_rapidocr_official": reports
        / "pdf-public-sample-gap-rapidocr-official-20260807.json",
        "sample_gap_native_ocr_hybrid": reports
        / "pdf-public-sample-gap-native-ocr-hybrid-20260807-v6.json",
        "cross_page_table_engineering_probe": reports
        / "native-ocr-hybrid-cross-page-table-4-20260807.json",
        "native_ocr_hybrid_overlay_smoke": reports
        / "native-ocr-hybrid-overlay-smoke-20260807.json",
        "native_ocr_hybrid_overlay_sparse_probe": reports
        / "native-ocr-hybrid-overlay-sparse-probe-20260807.json",
        "sample_gap_docling_preflight": reports
        / "pdf-public-sample-gap-docling-cpu-preflight-20260807.json",
        "rapidocr_adapter_dev": reports
        / "rapidocr-adapter-cross-page-20260807-v7.json",
        "native_pdf_layout_dev": reports
        / "native-pdf-layout-dev-20260807-v09.json",
        "native_pdf_layout_performance": reports
        / "native-pdf-layout-performance-20260807-v2.json",
        "native_pdf_decoder_resilience": reports
        / "native-pdf-layout-decoder-resilience-20260807.json",
        "selected8_gate": reports
        / "budgeted-structure-selected8-runtime-gate-20260806-rerun.json",
        "human_gold_queue": reports
        / "real-crossdomain-human-gold-queue-audit-20260806.json",
        "suite_binding": reports
        / "pdf-richtext-adversarial-v1.2-suite-binding-audit-20260806.json",
        "tool_comparison": reports
        / "pdf-richtext-adversarial-v1.1-tool-comparison-v2-20260731.json",
        "development_quality": reports
        / "paddle-vllm-cpu-layout-holdout50-table-repair-20260806.json",
        "formula_fallback_coverage": reports
        / "paddle-vllm-045-100p-formula-orphan-parenthesis-v7-visual-fallback-coverage-20260807.json",
        "formula_residual_probe": reports
        / "docling-formula-residual-probe-20260807.json",
        "export_audit": reports
        / "paddle-vllm-cpu-layout-holdout50-richtext-export-audit-20260806.json",
        "completion": reports / "pdf-richtext-completion-audit-20260806.json",
    }
    inputs = {name: report_or_empty(path) for name, path in paths.items()}

    coverage = inputs["coverage"]
    sample_gap_queue = inputs["sample_gap_queue"]
    sample_gap_acquired = inputs["sample_gap_acquired"]
    sample_gap_opendataloader_official = inputs[
        "sample_gap_opendataloader_official"
    ]
    sample_gap_opendataloader_output_audit = inputs[
        "sample_gap_opendataloader_output_audit"
    ]
    sample_gap_direct_ocr = inputs["sample_gap_direct_ocr"]
    sample_gap_rapidocr_run = inputs["sample_gap_rapidocr_run"]
    sample_gap_rapidocr_official = inputs["sample_gap_rapidocr_official"]
    sample_gap_native_ocr_hybrid = inputs["sample_gap_native_ocr_hybrid"]
    cross_page_table_engineering_probe = inputs[
        "cross_page_table_engineering_probe"
    ]
    native_ocr_hybrid_overlay_smoke = inputs["native_ocr_hybrid_overlay_smoke"]
    native_ocr_hybrid_overlay_sparse_probe = inputs[
        "native_ocr_hybrid_overlay_sparse_probe"
    ]
    native_ocr_hybrid_overlay_sparse_runtime = (
        native_ocr_hybrid_overlay_sparse_probe.get("runtime") or {}
    )
    native_ocr_hybrid_overlay_runtime = (
        native_ocr_hybrid_overlay_smoke.get("runtime") or {}
    )
    sample_gap_docling_preflight = inputs["sample_gap_docling_preflight"]
    docling_attempts = sample_gap_docling_preflight.get("full_23_page_attempts") or {}
    docling_full_candidate = (
        docling_attempts.get("table_enabled")
        or docling_attempts.get("no_tables")
        or {}
    )
    docling_table_enabled = docling_attempts.get("table_enabled") or {}
    rapidocr_adapter_dev = inputs["rapidocr_adapter_dev"]
    native_pdf_layout_dev = inputs["native_pdf_layout_dev"]
    native_pdf_layout_performance = inputs["native_pdf_layout_performance"]
    native_pdf_decoder_resilience = inputs["native_pdf_decoder_resilience"]
    coverage_summary = coverage.get("summary") or {}
    axes = [
        axis
        for axis in coverage.get("axes", [])
        if isinstance(axis, dict)
    ]
    direct_comparabilities = {
        "direct",
        "direct-public",
        "direct-presence-only",
        "behavioral-contract-single-document",
    }
    direct_below_target = [
        {
            "axis": str(axis.get("axis") or ""),
            "target_pages": int(axis.get("target_pages") or 0),
            "observed_pages": int(axis.get("observed_pages") or 0),
            "gap_pages": int(axis.get("gap_pages") or 0),
            "gap_kind": (
                "quantity"
                if int(axis.get("observed_pages") or 0)
                < int(axis.get("target_pages") or 0)
                else "contract"
            ),
        }
        for axis in axes
        if axis.get("comparability") in direct_comparabilities
        and axis.get("target_met") is False
    ]
    proxy_axes = [
        {
            "axis": str(axis.get("axis") or ""),
            "comparability": str(axis.get("comparability") or ""),
            "observed_pages": int(axis.get("observed_pages") or 0),
            "target_met": axis.get("target_met"),
        }
        for axis in axes
        if axis.get("comparability") != "direct"
    ]

    selected8 = inputs["selected8_gate"]
    selected8_preflight = selected8.get("preflight") or {}
    selected8_gpu = selected8_preflight.get("gpu_summary") or []
    selected8_resource_gate_passed = (
        selected8.get("status") == "COMPLETED"
        and bool(selected8_preflight.get("conversion_started"))
        and bool(selected8_gpu)
        and all(
            float(item.get("peak_utilization_percent") or 0) <= 10
            and float(item.get("peak_memory_delta_mib") or 0) <= 1000
            for item in selected8_gpu
            if isinstance(item, dict)
        )
    )

    queue = inputs["human_gold_queue"]
    human_review = queue.get("human_review") or {}
    reviewers_required = int(human_review.get("required_independent_reviewers") or 2)
    valid_submissions = int(human_review.get("valid_reviewer_submissions") or 0)
    verified_items = int(human_review.get("human_verified_items") or 0)
    human_gold_ready = (
        queue.get("status") == "PASS_QUEUE_READY_AWAITING_REVIEWERS"
        and valid_submissions >= reviewers_required
        and verified_items == int(queue.get("items") or 0)
        and bool(queue.get("score_eligible"))
    )

    binding = inputs["suite_binding"]
    binding_assertions = binding.get("assertions") or {}
    binding_passed = sum(bool(value) for value in binding_assertions.values())
    binding_total = len(binding_assertions)
    suite_binding_ready = (
        binding.get("status") == "PASS_SUITE_EVIDENCE_BOUND"
        and binding_total > 0
        and binding_passed == binding_total
        and binding.get("score_eligible") is False
    )

    comparison = inputs["tool_comparison"]
    comparison_benchmark = comparison.get("benchmark") or {}
    comparison_profiles = [
        {
            "framework": str(item.get("framework") or ""),
            "version": str(item.get("version") or ""),
            "mode": str(item.get("mode") or ""),
            "normalized_passed": int(
                ((item.get("normalized") or {}).get("total") or {}).get("passed")
                or 0
            ),
            "normalized_total": int(
                ((item.get("normalized") or {}).get("total") or {}).get("total")
                or 0
            ),
            "seconds_per_100_pages": float(
                ((item.get("semantic_runtime") or {}).get("seconds_per_100_pages")
                 or 0)
            ),
            "completion_required": bool(
                (item.get("semantic_runtime") or {}).get("completion_required")
            ),
        }
        for item in comparison.get("profiles", [])
        if isinstance(item, dict)
    ]
    comparable_tool_matrix = (
        comparison.get("status") == "COMPLETED"
        and comparison_benchmark.get("same_source_and_gold_for_all_tools") is True
        and len(comparison_profiles) >= 2
        and len({item["normalized_total"] for item in comparison_profiles}) == 1
        and int(comparison_benchmark.get("fact_checks") or 0) > 0
        and comparison_benchmark.get("holdout") is False
    )

    quality = inputs["development_quality"].get("quality") or {}
    formula_fallback = inputs["formula_fallback_coverage"]
    formula_residual_probe = inputs["formula_residual_probe"]
    export_audit = inputs["export_audit"]
    completion = inputs["completion"]
    gap_queue_pages = len(sample_gap_queue.get("public_page_queue") or [])
    acquired_records = sample_gap_acquired.get("records") or []
    gap_acquired_ready = (
        sample_gap_acquired.get("status") == "WRAPPED_PIXEL_AUDITED"
        and not sample_gap_acquired.get("failures")
        and len(acquired_records) == gap_queue_pages
        and bool(acquired_records)
        and sample_gap_acquired.get("score_eligible") is False
    )

    candidate_summary = sample_gap_opendataloader_official.get(
        "official_summary"
    ) or {}
    candidate_notebook = candidate_summary.get("notebook_metric_summary") or {}
    candidate_notebook_metrics = candidate_notebook.get("metrics") or {}

    def notebook_metric(name: str) -> float | None:
        value = candidate_notebook_metrics.get(name) or {}
        raw = value.get("raw")
        return float(raw) if isinstance(raw, (int, float)) else None

    candidate_benchmark = sample_gap_opendataloader_official.get("benchmark") or {}
    candidate_inventory = (
        sample_gap_opendataloader_official.get("prediction_inventory") or {}
    )
    candidate_eval_ready = (
        sample_gap_opendataloader_official.get("status") == "COMPLETED"
        and int(candidate_benchmark.get("page_count") or 0) == gap_queue_pages
        and int(candidate_inventory.get("expected_count") or 0) == gap_queue_pages
        and int(candidate_inventory.get("present_count") or 0) == gap_queue_pages
        and not candidate_inventory.get("missing")
        and not candidate_inventory.get("invalid_utf8")
        and not candidate_inventory.get("invalid_unicode_sentinels")
        and sample_gap_opendataloader_official.get("policy", {}).get(
            "network_disabled"
        )
        is True
    )
    candidate_evaluation = {
        "status": sample_gap_opendataloader_official.get("status")
        or "NOT_RUN",
        "framework": "OpenDataLoader PDF",
        "version": "2.5.0",
        "pages": int(candidate_benchmark.get("page_count") or 0),
        "prediction_present": int(candidate_inventory.get("present_count") or 0),
        "prediction_expected": int(candidate_inventory.get("expected_count") or 0),
        "ready": candidate_eval_ready,
        "metrics": {
            "text_block_edit_dist": notebook_metric("text_block_Edit_dist"),
            "display_formula_cdm": notebook_metric("display_formula_CDM"),
            "table_teds": notebook_metric("table_TEDS"),
            "table_teds_structure_only": notebook_metric(
                "table_TEDS_structure_only"
            ),
            "reading_order_edit_dist": notebook_metric("reading_order_Edit_dist"),
            "overall_notebook": float(candidate_notebook.get("overall_notebook"))
            if isinstance(candidate_notebook.get("overall_notebook"), (int, float))
            else None,
            "direction_note": (
                "OmniDocBench 的 Edit_dist 越低越好；CDM/TEDS 为结构/公式相似度，越高越好。"
            ),
        },
        "score_eligible": False,
        "claim_boundary": (
            "This is a candidate-only 23-page public-gap run. It is not Gold, not a "
            "holdout score, and cannot rank tools or prove universal 100% conversion."
        ),
        "output_audit": {
            "input_modality": sample_gap_opendataloader_output_audit.get(
                "input_modality"
            ),
            "all_pages_image_only": bool(
                sample_gap_opendataloader_output_audit.get("all_pages_image_only")
            ),
            "markdown_image_only_pages": int(
                sample_gap_opendataloader_output_audit.get(
                    "markdown_image_only_pages"
                )
                or 0
            ),
            "structured_image_only_pages": int(
                sample_gap_opendataloader_output_audit.get(
                    "structured_image_only_pages"
                )
                or 0
            ),
            "semantic_nonempty_pages": int(
                sample_gap_opendataloader_output_audit.get(
                    "markdown_semantic_nonempty_pages"
                )
                or 0
            ),
            "score_eligible": False,
            "report": relative(
                paths["sample_gap_opendataloader_output_audit"], root
            ),
        },
        "report": relative(paths["sample_gap_opendataloader_official"], root),
    }
    direct_ocr_probe = {
        "status": sample_gap_direct_ocr.get("status") or "NOT_RUN",
        "framework": "PaddleOCR-VL",
        "version": "1.6",
        "input_modality": sample_gap_direct_ocr.get("input_modality")
        or "direct_raster_image",
        "pages": int(sample_gap_direct_ocr.get("input_count") or 0),
        "pages_completed": int(
            (sample_gap_direct_ocr.get("output_health") or {}).get(
                "pages_completed"
            )
            or 0
        ),
        "pages_failed": int(
            (sample_gap_direct_ocr.get("output_health") or {}).get("pages_failed")
            or 0
        ),
        "gpu_preflight": sample_gap_direct_ocr.get("gpu_preflight") or {},
        "score_eligible": False,
        "claim_boundary": (
            "Direct-image OCR is a candidate-only diagnostic and remains blocked until "
            "the exclusive GPU gate passes; it cannot rank native-PDF extraction."
        ),
        "report": relative(paths["sample_gap_direct_ocr"], root),
    }
    rapid_summary = sample_gap_rapidocr_official.get("official_summary") or {}
    rapid_notebook = rapid_summary.get("notebook_metric_summary") or {}
    rapid_notebook_metrics = rapid_notebook.get("metrics") or {}

    def rapid_metric(name: str) -> float | None:
        value = rapid_notebook_metrics.get(name) or {}
        raw = value.get("raw")
        return float(raw) if isinstance(raw, (int, float)) else None

    rapid_benchmark = sample_gap_rapidocr_official.get("benchmark") or {}
    rapid_inventory = sample_gap_rapidocr_official.get("prediction_inventory") or {}
    rapid_health = sample_gap_rapidocr_run.get("output_health") or {}
    rapid_pages = int(rapid_benchmark.get("page_count") or sample_gap_rapidocr_run.get("input_count") or 0)
    rapid_elapsed = float(sample_gap_rapidocr_run.get("elapsed_seconds") or 0)
    rapidocr_evaluation = {
        "status": sample_gap_rapidocr_official.get("status") or sample_gap_rapidocr_run.get("status") or "NOT_RUN",
        "framework": "RapidOCR",
        "version": "3.9.2",
        "engine": "onnxruntime-cpu",
        "input_modality": "direct_raster_image",
        "pages": rapid_pages,
        "prediction_present": int(rapid_inventory.get("present_count") or 0),
        "prediction_expected": int(rapid_inventory.get("expected_count") or rapid_pages),
        "pages_completed": int(rapid_health.get("pages_completed") or 0),
        "detections": int(rapid_health.get("detections") or 0),
        "elapsed_seconds": rapid_elapsed,
        "seconds_per_100_pages": round(rapid_elapsed / rapid_pages * 100, 3) if rapid_pages else None,
        "metrics": {
            "text_block_edit_dist": rapid_metric("text_block_Edit_dist"),
            "display_formula_cdm": rapid_metric("display_formula_CDM"),
            "table_teds": rapid_metric("table_TEDS"),
            "table_teds_structure_only": rapid_metric("table_TEDS_structure_only"),
            "reading_order_edit_dist": rapid_metric("reading_order_Edit_dist"),
            "overall_notebook": float(rapid_notebook.get("overall_notebook"))
            if isinstance(rapid_notebook.get("overall_notebook"), (int, float))
            else None,
            "direction_note": "OmniDocBench 的 Edit_dist 越低越好；CDM/TEDS 越高越好。",
        },
        "output_health": {
            "pages_completed": int(rapid_health.get("pages_completed") or 0),
            "nonempty_pages": int(rapid_health.get("nonempty_pages") or 0),
            "replacement_characters": int(rapid_health.get("replacement_characters") or 0),
        },
        "score_eligible": False,
        "claim_boundary": (
            "CPU direct-image OCR candidate-only result. It is not a native-PDF score, "
            "not Human Gold, and cannot authorize universal 100% conversion."
        ),
        "run_report": relative(paths["sample_gap_rapidocr_run"], root),
        "official_report": relative(paths["sample_gap_rapidocr_official"], root),
    }
    hybrid_official = sample_gap_native_ocr_hybrid.get("official_evaluation") or {}
    hybrid_inventory = hybrid_official.get("prediction_inventory") or {}
    hybrid_routes = sample_gap_native_ocr_hybrid.get("route_totals") or {}
    native_ocr_hybrid_evaluation = {
        "status": sample_gap_native_ocr_hybrid.get("status") or "NOT_RUN",
        "framework": "Native/OCR hybrid",
        "version": str(sample_gap_native_ocr_hybrid.get("version") or "1.0.0"),
        "mode": str(sample_gap_native_ocr_hybrid.get("mode") or "native-first-cpu-ocr-fallback"),
        "input_modality": str(sample_gap_native_ocr_hybrid.get("input_modality") or "raster_wrapped_single_page_pdf"),
        "pages": int(sample_gap_native_ocr_hybrid.get("pages") or 0),
        "pages_completed": int(sample_gap_native_ocr_hybrid.get("pages_completed") or 0),
        "native_pages": int(hybrid_routes.get("native_pdf_layout") or 0),
        "ocr_fallback_pages": int(hybrid_routes.get("rapidocr_cpu") or 0),
        "route_reason_totals": dict(
            sample_gap_native_ocr_hybrid.get("route_reason_totals") or {}
        ),
        "native_route_rate": float(sample_gap_native_ocr_hybrid.get("native_route_rate") or 0),
        "ocr_fallback_rate": float(sample_gap_native_ocr_hybrid.get("ocr_fallback_rate") or 0),
        "blocks": int(sample_gap_native_ocr_hybrid.get("blocks") or 0),
        "elapsed_seconds": float(sample_gap_native_ocr_hybrid.get("elapsed_seconds") or 0),
        "seconds_per_100_pages": float(sample_gap_native_ocr_hybrid.get("seconds_per_100_pages") or 0),
        "replacement_characters": int(sample_gap_native_ocr_hybrid.get("replacement_characters") or 0),
        "validation_failures": int(sample_gap_native_ocr_hybrid.get("validation_failures") or 0),
        "validation_warnings": int(sample_gap_native_ocr_hybrid.get("validation_warnings") or 0),
        "prediction_present": int(hybrid_inventory.get("present_count") or 0),
        "prediction_expected": int(hybrid_inventory.get("expected_count") or sample_gap_native_ocr_hybrid.get("pages") or 0),
        "metrics": {
            "text_block_edit_dist": hybrid_official.get("text_block_edit_dist"),
            "display_formula_cdm": hybrid_official.get("display_formula_cdm"),
            "table_teds": hybrid_official.get("table_teds"),
            "table_teds_structure_only": hybrid_official.get(
                "table_teds_structure_only"
            ),
            "reading_order_edit_dist": hybrid_official.get("reading_order_edit_dist"),
        },
        "score_eligible": False,
        "claim_boundary": sample_gap_native_ocr_hybrid.get("claim_boundary") or "Candidate-only public-gap diagnostic; not a universal-100% claim.",
        "report": relative(paths["sample_gap_native_ocr_hybrid"], root),
        "official_report": str(hybrid_official.get("report") or relative(paths["sample_gap_native_ocr_hybrid"], root)),
    }
    adapter_profile = rapidocr_adapter_dev.get("conversion_profile") or {}
    adapter_summary = (
        (rapidocr_adapter_dev.get("representations") or {})
        .get("normalized", {})
        .get("summary", {})
        .get("total", {})
        or {}
    )
    adapter_pages = int(
        (rapidocr_adapter_dev.get("benchmark") or {}).get("semantic_gold_pages") or 0
    )
    adapter_elapsed = float(adapter_profile.get("elapsed_seconds") or 0)
    rapidocr_adapter_development = {
        "status": rapidocr_adapter_dev.get("status") or "NOT_RUN",
        "framework": "RapidOCR adapter",
        "version": str(adapter_profile.get("version") or "3.9.2"),
        "mode": str(adapter_profile.get("mode") or "cpu-raster-ocr"),
        "input_modality": "native_pdf_to_pdfium_raster_to_cpu_ocr",
        "documents": int(adapter_profile.get("completed_documents") or 0),
        "pages": adapter_pages,
        "elapsed_seconds": adapter_elapsed,
        "seconds_per_100_pages": round(adapter_elapsed / adapter_pages * 100, 3)
        if adapter_pages
        else None,
        "normalized_passed": int(adapter_summary.get("passed") or 0),
        "normalized_total": int(adapter_summary.get("total") or 0),
        "normalized_fact_check_rate": float(
            adapter_summary.get("fact_check_rate") or 0
        ),
        "source_audit_passed": bool(
            (rapidocr_adapter_dev.get("source_audit") or {}).get("passed")
        ),
        "score_eligible": False,
        "claim_boundary": (
            "Synthetic development-only CPU adapter run. It is not a public or "
            "holdout score and does not prove universal conversion accuracy."
        ),
        "report": relative(paths["rapidocr_adapter_dev"], root),
    }
    native_layout_profile = native_pdf_layout_dev.get("conversion_profile") or {}
    native_layout_representations = native_pdf_layout_dev.get("representations") or {}
    native_layout_raw_total = (
        native_layout_representations.get("raw", {})
        .get("summary", {})
        .get("total", {})
        or {}
    )
    native_layout_normalized_total = (
        native_layout_representations.get("normalized", {})
        .get("summary", {})
        .get("total", {})
        or {}
    )
    native_layout_pages = int(
        (native_pdf_layout_dev.get("benchmark") or {}).get("semantic_gold_pages") or 0
    )
    native_layout_elapsed = float(native_layout_profile.get("elapsed_seconds") or 0)
    native_pdf_layout_development = {
        "status": native_pdf_layout_dev.get("status") or "NOT_RUN",
        "framework": "Native PDF layout",
        "version": str(native_layout_profile.get("version") or "1.0.0"),
        "mode": str(native_layout_profile.get("mode") or "layout-safe"),
        "input_modality": "native_pdf_text_layer_with_coordinates_and_assets",
        "documents": int(native_layout_profile.get("completed_documents") or 0),
        "pages": native_layout_pages,
        "elapsed_seconds": native_layout_elapsed,
        "seconds_per_100_pages": round(native_layout_elapsed / native_layout_pages * 100, 3)
        if native_layout_pages
        else None,
        "raw_passed": int(native_layout_raw_total.get("passed") or 0),
        "raw_total": int(native_layout_raw_total.get("total") or 0),
        "normalized_passed": int(native_layout_normalized_total.get("passed") or 0),
        "normalized_total": int(native_layout_normalized_total.get("total") or 0),
        "normalized_fact_check_rate": float(
            native_layout_normalized_total.get("fact_check_rate") or 0
        ),
        "source_audit_passed": bool(
            (native_pdf_layout_dev.get("source_audit") or {}).get("passed")
        ),
        "score_eligible": False,
        "claim_boundary": (
            "Synthetic development-only deterministic native-text/layout candidate. "
            "The v08 raw and normalized representations both pass 720/720 on the "
            "frozen v1.2 development Gold, but this is not a public or holdout score "
            "and does not prove scanned-PDF or universal 100% conversion."
        ),
        "report": relative(paths["native_pdf_layout_dev"], root),
    }
    native_performance_budget = native_pdf_layout_performance.get("time_budget") or {}
    native_performance_summary = native_pdf_layout_performance.get("summary") or {}
    native_pdf_layout_performance_profile = {
        "status": native_pdf_layout_performance.get("status") or "NOT_RUN",
        "framework": "Native PDF layout",
        "version": str(
            (native_pdf_layout_performance.get("conversion_profile") or {}).get(
                "version"
            )
            or "1.0.0"
        ),
        "documents": int(
            (native_pdf_layout_performance.get("benchmark") or {}).get("documents")
            or 0
        ),
        "pages": int(
            (native_pdf_layout_performance.get("benchmark") or {}).get("pages") or 0
        ),
        "wall_seconds": float(native_performance_budget.get("wall_elapsed_seconds") or 0),
        "wall_seconds_per_100_pages": float(
            native_performance_budget.get("wall_seconds_per_100_pages") or 0
        ),
        "budget_seconds_per_100_pages": float(
            native_performance_budget.get("budget_seconds_per_100_pages") or 0
        ),
        "wall_budget_passed": bool(native_performance_budget.get("wall_budget_passed")),
        "all_documents_budget_passed": bool(
            native_performance_budget.get("all_documents_budget_passed")
        ),
        "pages_continuity_passed": int(
            native_performance_summary.get("pages_continuity_passed") or 0
        ),
        "pages_total": int(native_performance_summary.get("pages_total") or 0),
        "blocks": int(native_performance_summary.get("blocks") or 0),
        "copy_controls": int(native_performance_summary.get("copy_controls") or 0),
        "invalid_unicode_documents": int(
            native_performance_summary.get("invalid_unicode_documents") or 0
        ),
        "claim_boundary": (
            "Partial-Gold development performance and continuity only; no semantic "
            "Gold, holdout, or universal conversion claim."
        ),
        "report": relative(paths["native_pdf_layout_performance"], root),
    }
    decoder_facsimile = native_pdf_decoder_resilience.get("facsimile") or {}
    native_pdf_decoder_resilience_profile = {
        "status": native_pdf_decoder_resilience.get("status") or "NOT_RUN",
        "framework": str(
            native_pdf_decoder_resilience.get("framework") or "native-pdf-layout"
        ),
        "version": str(native_pdf_decoder_resilience.get("version") or "1.0.0"),
        "mode": str(native_pdf_decoder_resilience.get("mode") or "layout-safe"),
        "pages": int(native_pdf_decoder_resilience.get("pages") or 0),
        "pages_with_text": int(
            native_pdf_decoder_resilience.get("pages_with_text") or 0
        ),
        "page_errors": int(native_pdf_decoder_resilience.get("page_errors") or 0),
        "image_extraction_error_pages": int(
            native_pdf_decoder_resilience.get("image_extraction_error_pages") or 0
        ),
        "image_extraction_error_count": int(
            native_pdf_decoder_resilience.get("image_extraction_error_count") or 0
        ),
        "image_blocks_written": int(
            native_pdf_decoder_resilience.get("image_blocks_written") or 0
        ),
        "facsimile": {
            "renderer": decoder_facsimile.get("renderer"),
            "status": decoder_facsimile.get("status"),
            "pages": int(decoder_facsimile.get("pages") or 0),
            "dpi": decoder_facsimile.get("dpi"),
            "fallback_from": decoder_facsimile.get("fallback_from"),
        },
        "elapsed_seconds": float(
            native_pdf_decoder_resilience.get("elapsed_seconds") or 0
        ),
        "seconds_per_100_pages": native_pdf_decoder_resilience.get(
            "seconds_per_100_pages"
        ),
        "score_eligible": False,
        "claim_boundary": str(
            native_pdf_decoder_resilience.get("claim_boundary") or ""
        ),
        "report": relative(paths["native_pdf_decoder_resilience"], root),
        "run_report": native_pdf_decoder_resilience.get("run_report"),
    }

    blockers: list[str] = []
    if not selected8_resource_gate_passed:
        blockers.append(
            "selected-8 authoritative timing is not available until the exclusive GPU gate passes"
        )
    if not human_gold_ready:
        blockers.append(
            f"Human Gold requires {reviewers_required} independent reviewer submissions; "
            f"currently valid={valid_submissions}, verified_items={verified_items}"
        )
    if direct_below_target:
        blockers.append(
            "direct sample/contract axes remain unfulfilled: "
            + ", ".join(item["axis"] for item in direct_below_target)
        )
    if float(quality.get("image_description_coverage") or 0) < 1:
        blockers.append("development route has zero image-description coverage")
    if int(quality.get("formula_structural_failures") or 0) > 0:
        blockers.append(
            f"development route retains {int(quality.get('formula_structural_failures') or 0)} "
            "formula structural failures"
        )
    if not comparable_tool_matrix:
        blockers.append("same-source multi-tool comparison matrix is not comparable")
    if completion.get("release_ready") is not True:
        blockers.append(
            f"completion audit remains {completion.get('overall') or 'UNMEASURED'}"
        )

    # This is an operational replan, not a score.  Keep the public/Gold
    # boundary explicit: the CPU candidate is useful for diagnosis, while the
    # authority path still requires the frozen manifest, independent review,
    # and cross-platform contracts.
    replan = {
        "required": bool(blockers),
        "mode": (
            "GATE_CLOSURE_AND_EVIDENCE_COMPLETION"
            if blockers
            else "AUTHORITY_EVALUATION"
        ),
        "reason": (
            "The backend is healthy; progress is blocked by fail-closed evidence "
            "gates, shared GPU contention, and missing independent Gold—not by a "
            "conversion-service outage."
            if blockers
            else "All prerequisite gates are closed; proceed with the frozen authority matrix."
        ),
        "critical_path": [
            {
                "id": "gpu_gate",
                "priority": 0,
                "status": "BLOCKED" if not selected8_resource_gate_passed else "PASSED",
                "condition": "exclusive GPU utilization <=10%",
                "unblocks": ["selected8_authoritative_timing", "paddle_direct_ocr"],
            },
            {
                "id": "human_gold",
                "priority": 0,
                "status": "READY_FOR_REVIEW" if not human_gold_ready else "PASSED",
                "condition": (
                    f"{reviewers_required} independent submissions and "
                    f"{int(queue.get('items') or 0)} verified items"
                ),
                "unblocks": ["authority_score", "tool_ranking"],
            },
            {
                "id": "sample_contracts",
                "priority": 1,
                "status": "GAPS_REMAIN" if direct_below_target else "PASSED",
                "condition": "close direct quantity and cross-platform contract gaps",
                "unblocks": ["generalization_claim_boundary"],
            },
            {
                "id": "development_defects",
                "priority": 1,
                "status": "REVIEW_REQUIRED"
                if int(quality.get("formula_structural_failures") or 0) > 0
                or float(quality.get("image_description_coverage") or 0) < 1
                else "PASSED",
                "condition": "formula residuals and image-description coverage are resolved",
                "unblocks": ["release_candidate"],
            },
            {
                "id": "completion_audit",
                "priority": 2,
                "status": str(completion.get("overall") or "UNMEASURED"),
                "condition": "all authority and export checks pass",
                "unblocks": ["release_ready"],
            },
        ],
    "parallel_now": [
        "prepare two independent Human Gold review packets from the frozen 24-item queue",
        "compare the native-PDF layout candidate against OCR on born-digital pages and route only text-layer gaps to OCR",
        "annotate the synthetic 4-page cross-page-table dev case and keep it separate from public ranking",
            "close formula residuals with source-crop evidence; do not auto-rewrite",
            "specify LibreOffice/macOS/Safari/WebKit/desktop-paste export checks",
        ],
        "defer_until": [
            "PaddleOCR-VL direct-image and selected-8 runs until GPU utilization <=10%",
            "any universal-100% or public-ranking claim until Human Gold and holdout gates pass",
        ],
        "success_conditions": [
            "selected-8 completes on the frozen manifest under the exclusive GPU gate",
            f"Human Gold has {reviewers_required}/{reviewers_required} valid independent submissions",
            "direct sample and cross-platform contract gaps are zero",
            "completion audit reports RELEASE_READY",
        ],
    }

    result = {
        "schema_version": "falconest-pdf-richtext-evaluation-readiness-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "READY_FOR_AUTHORITY_GATES" if not blockers else "BLOCKED_PREREQUISITES",
        "score_eligible": False,
        "sample_coverage": {
            "source_report": relative(paths["coverage"], root),
            "summary": coverage_summary,
            "direct_axes_below_target": direct_below_target,
            "proxy_or_unmeasured_axes": proxy_axes,
            "sufficient_to_falsify_universal_100_percent": bool(
                coverage_summary.get("sample_set_sufficient_to_falsify_universal_100_percent")
            ),
            "sufficient_to_prove_universal_100_percent": bool(
                coverage_summary.get("sample_set_sufficient_to_prove_universal_100_percent")
            ),
            "gap_acquisition": {
                "status": sample_gap_queue.get("status") or "NOT_PLANNED",
                "public_queue_pages": len(sample_gap_queue.get("public_page_queue") or []),
                "mixed_script_planned": int(
                    ((sample_gap_queue.get("requested_axes") or {}).get("mixed_script") or {}).get(
                        "planned", 0
                    )
                ),
                "traditional_chinese_planned": int(
                    ((sample_gap_queue.get("requested_axes") or {}).get("traditional_chinese") or {}).get(
                        "planned", 0
                    )
                ),
                "math_pages_planned": int(
                    ((sample_gap_queue.get("requested_axes") or {}).get("math_pages") or {}).get(
                        "planned", 0
                    )
                ),
                "cross_page_tables_planned": int(
                    ((sample_gap_queue.get("requested_axes") or {}).get("cross_page_tables") or {}).get(
                        "planned", 0
                    )
                ),
                "cross_page_table_engineering_probe": {
                    "status": cross_page_table_engineering_probe.get("status")
                    or "NOT_RUN",
                    "pages": int(
                        cross_page_table_engineering_probe.get("page_count") or 0
                    ),
                    "native_pages": int(
                        (cross_page_table_engineering_probe.get("route_counts") or {}).get(
                            "native_pdf_layout", 0
                        )
                    ),
                    "table_parts": int(
                        (cross_page_table_engineering_probe.get("cross_page_table") or {}).get(
                            "parts", 0
                        )
                    ),
                    "continuation_links": int(
                        (cross_page_table_engineering_probe.get("cross_page_table") or {}).get(
                            "continuation_links", 0
                        )
                    ),
                    "semantic_probe_critical": int(
                        (cross_page_table_engineering_probe.get("validation") or {}).get(
                            "semantic_probe_critical", 0
                        )
                    ),
                    "validation": dict(
                        cross_page_table_engineering_probe.get("validation") or {}
                    ),
                    "score_eligible": False,
                    "report": relative(
                        paths["cross_page_table_engineering_probe"], root
                    ),
                    "claim_boundary": str(
                        cross_page_table_engineering_probe.get("claim_boundary") or ""
                    ),
                },
                "native_ocr_hybrid_overlay_smoke": {
                    "status": native_ocr_hybrid_overlay_smoke.get("status")
                    or "NOT_RUN",
                    "framework": native_ocr_hybrid_overlay_smoke.get("framework")
                    or "native-ocr-hybrid",
                    "version": native_ocr_hybrid_overlay_smoke.get("version") or "",
                    "mode": native_ocr_hybrid_overlay_smoke.get("mode") or "",
                    "pages": int(
                        (native_ocr_hybrid_overlay_smoke.get("source") or {}).get(
                            "pages", 0
                        )
                    ),
                    "elapsed_seconds": native_ocr_hybrid_overlay_runtime.get(
                        "elapsed_seconds"
                    ),
                    "seconds_per_100_pages_equivalent": native_ocr_hybrid_overlay_runtime.get(
                        "seconds_per_100_pages_equivalent"
                    ),
                    "route_counts": dict(
                        native_ocr_hybrid_overlay_runtime.get("route_counts") or {}
                    ),
                    "overlay_pages": int(native_ocr_hybrid_overlay_runtime.get("overlay_pages", 0)),
                    "overlay_blocks": int(native_ocr_hybrid_overlay_runtime.get("overlay_blocks", 0)),
                    "overlay_path_exercised": bool(
                        (native_ocr_hybrid_overlay_smoke.get("validation") or {}).get(
                            "overlay_path_exercised"
                        )
                    ),
                    "score_eligible": False,
                    "report": relative(paths["native_ocr_hybrid_overlay_smoke"], root),
                    "claim_boundary": str(
                        native_ocr_hybrid_overlay_smoke.get("claim_boundary") or ""
                    ),
                },
                "native_ocr_hybrid_overlay_sparse_probe": {
                    "status": native_ocr_hybrid_overlay_sparse_probe.get("status")
                    or "NOT_RUN",
                    "framework": native_ocr_hybrid_overlay_sparse_probe.get(
                        "framework"
                    )
                    or "native-ocr-hybrid",
                    "version": native_ocr_hybrid_overlay_sparse_probe.get("version")
                    or "",
                    "mode": native_ocr_hybrid_overlay_sparse_probe.get("mode") or "",
                    "pages": int(
                        (native_ocr_hybrid_overlay_sparse_probe.get("source") or {}).get(
                            "pages", 0
                        )
                    ),
                    "elapsed_seconds": native_ocr_hybrid_overlay_sparse_runtime.get(
                        "elapsed_seconds"
                    ),
                    "seconds_per_100_pages_equivalent": native_ocr_hybrid_overlay_sparse_runtime.get(
                        "seconds_per_100_pages_equivalent"
                    ),
                    "route_reason": native_ocr_hybrid_overlay_sparse_runtime.get(
                        "route_reason"
                    ),
                    "route_counts": dict(
                        native_ocr_hybrid_overlay_sparse_runtime.get("route_counts")
                        or {}
                    ),
                    "native_probe": dict(
                        native_ocr_hybrid_overlay_sparse_runtime.get("native_probe")
                        or {}
                    ),
                    "native_overlay": dict(
                        native_ocr_hybrid_overlay_sparse_runtime.get("native_overlay")
                        or {}
                    ),
                    "overlay_path_exercised": bool(
                        (native_ocr_hybrid_overlay_sparse_probe.get("validation") or {}).get(
                            "overlay_path_exercised"
                        )
                    ),
                    "score_eligible": False,
                    "report": relative(
                        paths["native_ocr_hybrid_overlay_sparse_probe"], root
                    ),
                    "claim_boundary": str(
                        native_ocr_hybrid_overlay_sparse_probe.get("claim_boundary")
                        or ""
                    ),
                },
                "acquired_status": sample_gap_acquired.get("status") or "NOT_ACQUIRED",
                "acquired_pages": len(acquired_records),
                "pixel_audited_pages": sum(
                    1
                    for item in acquired_records
                    if isinstance(item, dict)
                    and (item.get("embedded_pixel_audit") or {}).get(
                        "decoded_pixel_byte_equivalent"
                    )
                    is True
                ),
                "acquired_score_eligible": bool(
                    sample_gap_acquired.get("score_eligible")
                ),
                "score_eligible": False,
                "report": relative(paths["sample_gap_queue"], root),
                "acquired_report": relative(paths["sample_gap_acquired"], root),
                "candidate_evaluation": candidate_evaluation,
                "direct_ocr_probe": direct_ocr_probe,
                "rapidocr_evaluation": rapidocr_evaluation,
                "native_ocr_hybrid_evaluation": native_ocr_hybrid_evaluation,
                "docling_public_gap_preflight": {
                    "status": sample_gap_docling_preflight.get("status") or "NOT_RUN",
                    "framework": sample_gap_docling_preflight.get("framework") or "Docling",
                    "version": sample_gap_docling_preflight.get("version") or "",
                    "conversion_started": bool(
                        (sample_gap_docling_preflight.get("failure") or {}).get(
                            "conversion_started"
                        )
                    ),
                    "predictions_present": int(
                        (sample_gap_docling_preflight.get("failure") or {}).get(
                            "predictions_present"
                        )
                        or 0
                    ),
                    "onnxruntime_import": bool(
                        (sample_gap_docling_preflight.get("dependency_preflight") or {}).get(
                            "onnxruntime_import"
                        )
                    ),
                    "replacement_characters": int(
                        (sample_gap_docling_preflight.get("smoke_output") or {}).get(
                            "replacement_characters"
                        )
                        or 0
                    ),
                    "mojibake_markers": int(
                        (sample_gap_docling_preflight.get("smoke_output") or {}).get(
                            "mojibake_markers"
                        )
                        or 0
                    ),
                    "full_run_status": str(
                        docling_full_candidate.get("status") or "NOT_RUN"
                    ),
                    "full_run_pages": int(
                        docling_full_candidate.get("input_pages") or 0
                    ),
                    "full_run_seconds_per_100_pages": docling_full_candidate.get(
                        "seconds_per_100_pages"
                    ),
                    "full_run_text_edit_dist": (
                        docling_full_candidate.get("official_evaluator") or {}
                    ).get("text_block_edit_dist"),
                    "full_run_formula_cdm": (
                        docling_full_candidate.get("official_evaluator") or {}
                    ).get("display_formula_cdm"),
                    "full_run_table_teds": (
                        docling_full_candidate.get("official_evaluator") or {}
                    ).get("table_teds"),
                    "full_run_reading_order_edit_dist": (
                        docling_full_candidate.get("official_evaluator") or {}
                    ).get("reading_order_edit_dist"),
                    "table_enabled_status": str(
                        docling_table_enabled.get("status") or "NOT_RUN"
                    ),
                    "score_eligible": False,
                    "claim_boundary": sample_gap_docling_preflight.get(
                        "claim_boundary"
                    )
                    or "Candidate-only preflight; not a score.",
                    "report": relative(paths["sample_gap_docling_preflight"], root),
                },
                "rapidocr_adapter_development": rapidocr_adapter_development,
                "native_pdf_layout_development": native_pdf_layout_development,
                "native_pdf_layout_performance": native_pdf_layout_performance_profile,
                "native_pdf_decoder_resilience": native_pdf_decoder_resilience_profile,
            },
        },
        "tool_comparison": {
            "suite_id": comparison_benchmark.get("suite_id"),
            "same_source_and_gold": bool(
                comparison_benchmark.get("same_source_and_gold_for_all_tools")
            ),
            "profiles": comparison_profiles,
            "profile_count": len(comparison_profiles),
            "comparable": comparable_tool_matrix,
            "holdout": bool(comparison_benchmark.get("holdout")),
            "score_eligible": False,
            "claim_boundary": (
                "This matrix is a same-source development comparison. It does not "
                "rank the v1.2 single-tool candidate, prove real-world accuracy, "
                "or authorize a universal 100% claim."
            ),
            "source_report": relative(paths["tool_comparison"], root),
        },
        "gates": {
            "selected8_resource_gate": {
                "passed": selected8_resource_gate_passed,
                "status": selected8.get("status"),
                "blockers": selected8.get("blockers") or [],
                "conversion_started": bool(selected8_preflight.get("conversion_started")),
                "gpu_summary": selected8_gpu,
                "report": relative(paths["selected8_gate"], root),
            },
            "human_gold": {
                "passed": human_gold_ready,
                "queue_status": queue.get("status"),
                "items": int(queue.get("items") or 0),
                "reviewers_required": reviewers_required,
                "valid_submissions": valid_submissions,
                "verified_items": verified_items,
                "score_eligible": bool(queue.get("score_eligible")),
                "report": relative(paths["human_gold_queue"], root),
            },
            "suite_binding": {
                "passed": suite_binding_ready,
                "suite_id": binding.get("suite_id"),
                "assertions_passed": binding_passed,
                "assertions_total": binding_total,
                "score_eligible": bool(binding.get("score_eligible")),
                "report": relative(paths["suite_binding"], root),
            },
            "local_export_contracts": {
                "passed": export_audit.get("status") == "PASS_LOCAL_EXPORT_CONTRACTS",
                "status": export_audit.get("status"),
                "markdown_span_preserved": bool(
                    (export_audit.get("checks") or {}).get(
                        "markdown_span_tables_preserved"
                    )
                ),
                "report": relative(paths["export_audit"], root),
            },
        },
        "latest_development_diagnostic": {
            "pages": int(quality.get("pages") or 0),
            "represented_pages": int(quality.get("represented_pages") or 0),
            "blocks": int(quality.get("blocks") or 0),
            "formula_structural_failures": int(
                quality.get("formula_structural_failures") or 0
            ),
            "katex_failures": int(quality.get("katex_failures") or 0),
            "image_description_coverage": float(
                quality.get("image_description_coverage") or 0
            ),
            "natural_language_coverage": float(
                quality.get("natural_language_coverage") or 0
            ),
            "wall_seconds": float(
                (inputs["development_quality"].get("runtime") or {}).get(
                    "wall_seconds"
                )
                or inputs["development_quality"].get("wall_seconds")
                or 0
            ),
            "replacement_characters": int(
                quality.get("unicode_replacement_characters") or 0
            ),
            "formula_visual_fallback_residual_blocks": int(
                formula_fallback.get("display_formula_residual_blocks") or 0
            ),
            "formula_visual_fallback_blocks": int(
                formula_fallback.get("display_formula_fallback_blocks") or 0
            ),
            "formula_visual_fallback_coverage": float(
                formula_fallback.get("display_formula_fallback_coverage") or 0
            ),
            "formula_visual_fallback_report": relative(
                paths["formula_fallback_coverage"], root
            ),
            "formula_residual_probe_status": str(
                formula_residual_probe.get("status") or "MISSING"
            ),
            "formula_residual_probe_pages": int(
                formula_residual_probe.get("pages") or 0
            ),
            "formula_residual_probe_pages_completed": int(
                formula_residual_probe.get("pages_completed") or 0
            ),
            "formula_residual_probe_seconds_per_100_pages": float(
                formula_residual_probe.get("seconds_per_100_pages_equivalent") or 0
            ),
            "formula_residual_probe_report": relative(
                paths["formula_residual_probe"], root
            ),
            "score_eligible": False,
            "report": relative(paths["development_quality"], root),
        },
        "blockers": blockers,
        "replan": replan,
        "next_actions": [
            (
                "run every compared tool on the 23 wrapped candidate pages, then create independent Gold"
                if gap_acquired_ready
                else "download and wrap the candidate-only public sample gap queue; keep it out of scores until converted and Gold-verified"
            ),
            "wait for GPU utilization <=10% and run selected-8 once under the frozen manifest",
            "obtain two independent Human Gold submissions and adjudicate disagreements",
            "fill quantity gaps for mixed-script, traditional-Chinese, non-CJK and math; close cross-page and cross-platform contract gaps",
            "resolve formula residuals with source crops and exact review before any automatic replacement",
            (
                "fix Docling CPU Chinese encoding/mojibake in the one-page smoke before expanding to 23 public-gap pages"
                if sample_gap_docling_preflight.get("status")
                == "COMPLETED_CPU_SMOKE_WITH_ENCODING_FAILURE"
                else (
                    "evaluate a separately budgeted 23-page Docling CPU candidate run with byte-level UTF-8 and semantic audits"
                    if sample_gap_docling_preflight.get("status")
                    == "COMPLETED_CPU_SMOKE_CANDIDATE_ONLY"
                    else (
                        "compare the completed Docling table-enabled candidate against the same-source methods, keeping it candidate-only until independent Gold"
                        if sample_gap_docling_preflight.get("status")
                        == "COMPLETED_PUBLIC_GAP_TABLE_ENABLED_CANDIDATE_ONLY"
                        else (
                            "install and pin an offline Docling table-structure model, then rerun the 23-page table-enabled candidate"
                            if sample_gap_docling_preflight.get("status")
                            == "COMPLETED_PUBLIC_GAP_NO_TABLES_CANDIDATE_ONLY"
                            else "run Docling CPU public-gap smoke only after its offline OCR dependency preflight passes"
                        )
                    )
                )
            ),
            "measure DOCX/HTML visual parity on LibreOffice, macOS, Safari/WebKit and desktop paste",
        ],
        "claim_boundary": (
            "This report is a fail-closed readiness snapshot. It proves only that the "
            "named evidence was inspected and gates were evaluated; it does not prove "
            "PDF semantic accuracy, pixel equivalence, cross-platform parity, or universal 100% conversion."
        ),
        "reports": {name: relative(path, root) for name, path in paths.items()},
    }
    output = (
        args.output.resolve()
        if args.output is not None
        else reports / "pdf-richtext-evaluation-readiness-20260807.json"
    )
    if output.exists() and not args.force:
        raise FileExistsError(f"refusing to overwrite {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "blockers": len(blockers),
                "direct_axes_below_target": len(direct_below_target),
                "tool_matrix_comparable": comparable_tool_matrix,
                "output": relative(output, root),
            },
            ensure_ascii=False,
        )
    )
    return 0 if not blockers else 2


if __name__ == "__main__":
    raise SystemExit(main())
