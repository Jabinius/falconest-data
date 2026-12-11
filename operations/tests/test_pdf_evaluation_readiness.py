from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks" / "reports" / "pdf-richtext-evaluation-readiness-20260807.json"


def test_current_evaluation_readiness_is_fail_closed() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8-sig"))

    assert report["status"] == "BLOCKED_PREREQUISITES"
    assert report["score_eligible"] is False
    assert report["tool_comparison"]["comparable"] is True
    assert report["tool_comparison"]["score_eligible"] is False
    assert report["gates"]["selected8_resource_gate"]["passed"] is False
    assert report["gates"]["human_gold"]["passed"] is False
    assert report["gates"]["suite_binding"]["passed"] is True
    assert report["gates"]["local_export_contracts"]["markdown_span_preserved"] is True
    assert report["latest_development_diagnostic"]["replacement_characters"] == 0
    assert report["latest_development_diagnostic"]["formula_visual_fallback_residual_blocks"] == 3
    assert report["latest_development_diagnostic"]["formula_visual_fallback_blocks"] == 3
    assert report["latest_development_diagnostic"]["formula_visual_fallback_coverage"] == 1.0
    assert report["latest_development_diagnostic"]["formula_residual_probe_status"] == "TIMEOUT_INCONCLUSIVE"
    assert report["latest_development_diagnostic"]["formula_residual_probe_pages"] == 3
    assert report["latest_development_diagnostic"]["formula_residual_probe_pages_completed"] == 0
    assert report["latest_development_diagnostic"]["formula_residual_probe_seconds_per_100_pages"] == 20000.0
    gaps = {
        item["axis"]: item
        for item in report["sample_coverage"]["direct_axes_below_target"]
    }
    assert gaps["mixed_script"]["gap_kind"] == "quantity"
    assert gaps["cross_platform_render_and_copy"]["gap_kind"] == "contract"
    assert gaps["cross_platform_render_and_copy"]["gap_pages"] == 0
    queue = report["sample_coverage"]["gap_acquisition"]
    assert queue["public_queue_pages"] == 23
    assert queue["mixed_script_planned"] == 13
    assert queue["traditional_chinese_planned"] == 5
    assert queue["math_pages_planned"] == 5
    assert queue["cross_page_tables_planned"] == 0
    overlay_smoke = queue["native_ocr_hybrid_overlay_smoke"]
    assert overlay_smoke["status"] == "COMPLETED_ENGINEERING_SMOKE_CANDIDATE_ONLY"
    assert overlay_smoke["mode"] == "native-first-cpu-ocr-fallback-with-native-overlays"
    assert overlay_smoke["pages"] == 3
    assert overlay_smoke["route_counts"] == {
        "native_pdf_layout": 3,
        "rapidocr_cpu": 0,
    }
    assert overlay_smoke["overlay_pages"] == overlay_smoke["overlay_blocks"] == 0
    assert overlay_smoke["overlay_path_exercised"] is False
    assert overlay_smoke["score_eligible"] is False
    sparse_probe = queue["native_ocr_hybrid_overlay_sparse_probe"]
    assert sparse_probe["status"] == "COMPLETED_ENGINEERING_PROBE_CANDIDATE_ONLY"
    assert sparse_probe["route_reason"] == "sparse_text_layer_with_large_raster"
    assert sparse_probe["route_counts"] == {
        "native_pdf_layout": 0,
        "rapidocr_cpu": 1,
    }
    assert sparse_probe["overlay_path_exercised"] is True
    assert sparse_probe["native_overlay"]["rejected_duplicate"] == 1
    assert sparse_probe["score_eligible"] is False
    assert queue["acquired_status"] == "WRAPPED_PIXEL_AUDITED"
    assert queue["acquired_pages"] == 23
    assert queue["pixel_audited_pages"] == 23
    assert queue["acquired_score_eligible"] is False
    assert queue["score_eligible"] is False
    candidate = queue["candidate_evaluation"]
    assert candidate["status"] == "COMPLETED"
    assert candidate["framework"] == "OpenDataLoader PDF"
    assert candidate["pages"] == 23
    assert candidate["prediction_present"] == candidate["prediction_expected"] == 23
    assert candidate["ready"] is True
    assert candidate["score_eligible"] is False
    assert candidate["metrics"]["text_block_edit_dist"] == 1.0
    assert candidate["metrics"]["display_formula_cdm"] == 0.0
    assert candidate["metrics"]["table_teds"] == 0.0
    output_audit = candidate["output_audit"]
    assert output_audit["all_pages_image_only"] is True
    assert output_audit["markdown_image_only_pages"] == 23
    assert output_audit["structured_image_only_pages"] == 23
    assert output_audit["semantic_nonempty_pages"] == 0
    assert output_audit["score_eligible"] is False
    direct_ocr = queue["direct_ocr_probe"]
    assert direct_ocr["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert direct_ocr["framework"] == "PaddleOCR-VL"
    assert direct_ocr["pages"] == 23
    assert direct_ocr["pages_completed"] == 0
    assert direct_ocr["gpu_preflight"]["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert direct_ocr["score_eligible"] is False
    rapid = queue["rapidocr_evaluation"]
    assert rapid["status"] == "COMPLETED"
    assert rapid["framework"] == "RapidOCR"
    assert rapid["pages"] == rapid["pages_completed"] == 23
    assert rapid["prediction_present"] == rapid["prediction_expected"] == 23
    assert rapid["metrics"]["text_block_edit_dist"] < 0.3
    assert rapid["metrics"]["reading_order_edit_dist"] < 0.4
    assert rapid["metrics"]["display_formula_cdm"] > 0.2
    assert rapid["metrics"]["table_teds"] == 0.0
    assert rapid["output_health"]["replacement_characters"] == 0
    assert rapid["score_eligible"] is False
    hybrid = queue["native_ocr_hybrid_evaluation"]
    assert hybrid["status"] == "COMPLETED_CANDIDATE_ONLY"
    assert hybrid["pages"] == hybrid["pages_completed"] == 23
    assert hybrid["native_pages"] == 0
    assert hybrid["ocr_fallback_pages"] == 23
    assert hybrid["prediction_present"] == hybrid["prediction_expected"] == 23
    assert hybrid["metrics"]["text_block_edit_dist"] < 0.3
    assert hybrid["metrics"]["reading_order_edit_dist"] < 0.4
    assert hybrid["metrics"]["display_formula_cdm"] > 0.2
    assert hybrid["metrics"]["table_teds"] > 0.8
    assert hybrid["metrics"]["table_teds_structure_only"] > 0.9
    assert hybrid["replacement_characters"] == 0
    assert hybrid["validation_failures"] == 0
    assert hybrid["score_eligible"] is False
    adapter = queue["rapidocr_adapter_development"]
    assert adapter["status"] == "COMPLETED"
    assert adapter["framework"] == "RapidOCR adapter"
    assert adapter["documents"] == 2
    assert adapter["pages"] == 17
    assert adapter["source_audit_passed"] is True
    assert adapter["normalized_passed"] == 42
    assert adapter["normalized_total"] == 720
    assert adapter["score_eligible"] is False
    native_layout = queue["native_pdf_layout_development"]
    assert native_layout["status"] == "COMPLETED"
    assert native_layout["framework"] == "Native PDF layout"
    assert native_layout["documents"] == 2
    assert native_layout["pages"] == 17
    assert native_layout["raw_passed"] == native_layout["raw_total"] == 720
    assert native_layout["normalized_passed"] == native_layout["normalized_total"] == 720
    assert native_layout["normalized_total"] == 720
    assert native_layout["seconds_per_100_pages"] < 30 * 60
    assert native_layout["source_audit_passed"] is True
    assert native_layout["score_eligible"] is False
    native_perf = queue["native_pdf_layout_performance"]
    assert native_perf["status"] == "COMPLETED"
    assert native_perf["documents"] == 4
    assert native_perf["pages"] == 400
    assert native_perf["pages_continuity_passed"] == native_perf["pages_total"] == 400
    assert native_perf["copy_controls"] == native_perf["blocks"] == 29900
    assert native_perf["invalid_unicode_documents"] == 0
    assert native_perf["wall_budget_passed"] is True
    assert native_perf["all_documents_budget_passed"] is True
    assert native_perf["wall_seconds_per_100_pages"] < 1800
    decoder = queue["native_pdf_decoder_resilience"]
    assert decoder["status"] == "COMPLETED"
    assert decoder["pages"] == decoder["pages_with_text"] == 100
    assert decoder["page_errors"] == 0
    assert decoder["image_extraction_error_pages"] == 27
    assert decoder["facsimile"]["renderer"] == "PDFium"
    assert decoder["facsimile"]["pages"] == 100
    assert decoder["score_eligible"] is False
    assert report["blockers"]
    replan = report["replan"]
    assert replan["required"] is True
    assert replan["mode"] == "GATE_CLOSURE_AND_EVIDENCE_COMPLETION"
    assert "backend is healthy" in replan["reason"]
    critical = {item["id"]: item for item in replan["critical_path"]}
    assert critical["gpu_gate"]["status"] == "BLOCKED"
    assert critical["human_gold"]["status"] == "READY_FOR_REVIEW"
    assert critical["sample_contracts"]["status"] == "GAPS_REMAIN"
    assert replan["parallel_now"]
    assert replan["defer_until"]
