import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "evaluate_budgeted_structure_prerouter_v1.py"
SPEC = importlib.util.spec_from_file_location("budgeted_structure_prerouter", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
REPORT = ROOT / "benchmarks" / "reports" / "budgeted-structure-prerouter-oof-v1-20260805.json"


def test_prerouter_is_oof_budget_capped_and_not_promoted():
    value = json.loads(REPORT.read_text(encoding="utf-8"))
    assert value["status"] == "DEVELOPMENT_OOF_PREROUTER_DIAGNOSTIC_NOT_PROMOTED"
    assert value["holdout"] is False
    assert value["promoted"] is False
    assert value["gold_used_at_inference"] is False
    assert value["gold_used_for_development_weight_fitting"] is True
    assert value["selection_uses_only_input_and_docling_output"] is True
    assert value["all_pages_retained_in_scoring"] is True
    assert all("mineru" not in name for name in value["feature_names"])
    assert value["budget"]["selected_unique_pages"] == 36
    assert value["budget"]["selected_specialist_pages"] == value["budget"]["specialist_page_slots"]
    assert value["budget"]["within_budget_projection"] is True
    assert value["budget"]["actual_selected_page_runtime_measured"] is False
    assert value["budget_matched_oracle_upper_bound"]["uses_gold_for_selection"] is True
    assert value["budget_matched_oracle_upper_bound"]["deployable"] is False
    assert value["budget_matched_random_reference"]["seed"] == 20260805
    assert value["budget_matched_random_reference"]["draws"] == 10_000
    assert 0 <= value["budget_matched_random_reference"]["fraction_draws_at_or_below_oof_policy"] <= 1
    assert len(value["page_predictions"]) == 70
    assert "not measured" in value["claim_boundary"]
