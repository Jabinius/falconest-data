import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_structure_method_matrix_v1.py"
SPEC = importlib.util.spec_from_file_location("structure_matrix_v1", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
REPORT = ROOT / "benchmarks" / "reports" / "structure40-mineru-docling-same-page-matrix-v1-20260805.json"


def test_structure_matrix_is_same_page_scoped_and_budget_honest():
    value = json.loads(REPORT.read_text(encoding="utf-8"))
    assert value["status"] == "COMPLETED_DEVELOPMENT_SAME_PAGE_MATRIX"
    assert value["selection_prediction_blind"] is True
    assert value["selection_failure_score_blind"] is True
    assert value["same_pages_for_all_methods_per_axis"] is True
    assert value["holdout"] is False
    assert value["full_richtext_score_eligible"] is False
    assert value["automatic_framework_promotion"] is False
    assert value["axes"]["table"]["same_page_count"] == 20
    assert value["axes"]["reading_order"]["same_page_count"] == 20
    assert len(value["axes"]["table"]["rows"]) == 20
    assert len(value["axes"]["reading_order"]["rows"]) == 20
    runs = {item["method"]: item for item in value["method_runs"]}
    assert runs["mineru-3.4.4-hybrid-high"]["within_strict_100_page_budget"] is False
    assert runs["docling-2.114.0-standard-accurate"]["within_strict_100_page_budget"] is True
    assert "not a new actual-100" in value["claim_boundary"]
