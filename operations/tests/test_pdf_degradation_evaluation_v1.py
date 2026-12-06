from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json"


def _load_evaluator():
    path = ROOT / "scripts/evaluate_pdf_degradation_matrix_v1.py"
    spec = importlib.util.spec_from_file_location("evaluate_pdf_degradation_matrix_v1", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prediction(pages: list[dict]) -> dict:
    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    return {
        "schema_version": "falconest-pdf-degradation-prediction-1.0",
        "framework": "test-framework",
        "version": "1.0",
        "mode": "test",
        "source_pdf": matrix["output_pdf"],
        "source_pdf_sha256": matrix["output_pdf_sha256"],
        "elapsed_seconds": 42.0,
        "pages": pages,
    }


def test_missing_pages_remain_in_scope_and_score_zero(tmp_path: Path) -> None:
    evaluator = _load_evaluator()
    prediction_path = tmp_path / "prediction.json"
    prediction_path.write_text(json.dumps(_prediction([])), encoding="utf-8")
    report = evaluator.evaluate(MATRIX, prediction_path)
    assert report["status"] == "COMPLETED_WITH_PAGE_FAILURES"
    assert report["score_eligible"] is True
    assert report["page_accounting"]["failed_or_missing"] == 42
    assert report["page_accounting"]["semantic_empty"] == 0
    assert report["page_accounting"]["failed_pages_are_scored_as_empty"] is True
    total = report["representation"]["summary"]["total"]
    assert total["total"] > 0
    assert total["passed"] == 0
    assert total["fact_check_rate"] == 0.0
    assert report["primary_metric"]["score"] == 0.0
    assert len(report["robustness"]["semantic_core"]["by_transform"]) == 6
    assert len(report["robustness"]["semantic_core"]["by_independent_source_page"]) == 7
    assert report["robustness"]["exclusion_safety"]["eligible_after_visible_transcription"] == 0


def test_duplicate_or_out_of_scope_pages_invalidate_report(tmp_path: Path) -> None:
    evaluator = _load_evaluator()
    prediction = _prediction(
        [
            {"page_number": 1, "markdown": "first"},
            {"page_number": 1, "markdown": "duplicate"},
            {"page_number": 43, "markdown": "extra"},
        ]
    )
    prediction_path = tmp_path / "prediction.json"
    prediction_path.write_text(json.dumps(prediction), encoding="utf-8")
    report = evaluator.evaluate(MATRIX, prediction_path)
    assert report["status"] == "INVALID"
    assert report["score_eligible"] is False
    assert report["page_accounting"]["duplicate_pages"] == [1]
    assert report["page_accounting"]["extra_pages"] == [43]


def test_rasterized_object_axes_are_not_scored(tmp_path: Path) -> None:
    evaluator = _load_evaluator()
    prediction_path = tmp_path / "prediction.json"
    prediction_path.write_text(json.dumps(_prediction([])), encoding="utf-8")
    report = evaluator.evaluate(MATRIX, prediction_path)
    scored_types = set(report["representation"]["summary"]["by_type"])
    assert "link_semantic" not in scored_types
    assert "style_semantic" not in scored_types
    assert "form_field" not in scored_types
    assert report["benchmark"]["derived_pages_are_not_independent_samples"] is True
    assert report["conversion_profile"]["seconds_per_100_pages"] == 100.0
