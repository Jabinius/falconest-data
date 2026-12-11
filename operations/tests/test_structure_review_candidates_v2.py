import hashlib
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_structure_review_candidates_v2.py"
SPEC = importlib.util.spec_from_file_location("structure_review_v2", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
MANIFEST = ROOT / "benchmarks" / "gold-candidates" / "structure-candidates-40-20260805.json"


def test_structure_manifest_is_diverse_prediction_blind_and_non_scoreable():
    value = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert value["item_count"] == 40
    assert value["axis_counts"] == {"table": 20, "reading_order": 20}
    assert value["holdout"] is False
    assert value["human_verified"] is False
    assert value["score_eligible"] is False
    assert len(value["attribute_coverage"]["data_source"]) >= 6
    assert len(value["attribute_coverage"]["language"]) >= 3
    assert len(value["attribute_coverage"]["layout"]) >= 4
    assert len({item["id"] for item in value["items"]}) == 40
    for item in value["items"]:
        evidence = item["selection_evidence"]
        assert evidence["uses_model_prediction"] is False
        assert evidence["uses_failure_score"] is False
        assert all("mineru" not in key.casefold() for key in evidence)
        asset = ROOT / item["visual"]["path"]
        assert asset.is_file()
        assert hashlib.sha256(asset.read_bytes()).hexdigest() == item["visual"]["sha256"]
