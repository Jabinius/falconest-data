import hashlib
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "freeze_budgeted_structure_selected_manifest.py"
SPEC = importlib.util.spec_from_file_location("freeze_budgeted_structure", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
FROZEN = ROOT / "benchmarks" / "cases" / "budgeted-structure-mineru-selected8-runtime-20260805" / "manifest.json"


def test_selected8_runtime_manifest_is_frozen_from_policy_before_measurement():
    value = json.loads(FROZEN.read_text(encoding="utf-8"))
    assert value["status"] == "FROZEN_BEFORE_ACTUAL_SELECTED_PAGE_RUNTIME"
    assert len(value["items"]) == 8
    assert len({item["id"] for item in value["items"]}) == 8
    assert all(item["split"] == "dev" for item in value["items"])
    assert value["selection"]["selected_count"] == 8
    assert value["selection"]["gold_used_at_inference"] is False
    assert value["selection"]["gold_used_for_development_weight_fitting"] is True
    assert value["selection"]["holdout"] is False
    assert value["selection"]["selection_frozen_before_runtime_measurement"] is True
    policy = Path(value["selection"]["source_policy_report"])
    assert hashlib.sha256(policy.read_bytes()).hexdigest() == value["selection"]["source_policy_report_sha256"]
