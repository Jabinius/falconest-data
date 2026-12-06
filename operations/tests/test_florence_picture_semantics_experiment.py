import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_florence_picture_semantics_experiment.py"
SPEC = importlib.util.spec_from_file_location("florence_picture_semantics", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def test_fixed5_selection_excludes_reference_candidate():
    manifest_path = (
        ROOT / "benchmarks" / "gold-candidates" / "region-gold-candidates-15-20260803.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = MODULE.select_inputs(manifest, ROOT)

    assert len(selected) == 5
    assert all("reference_candidate" not in item for item in selected)
    assert all(Path(item["image_path"]).is_file() for item in selected)


def test_report_header_is_explicitly_not_score_eligible():
    header = MODULE.build_report_header(
        manifest_path=Path("manifest.json"),
        model_path=Path("model"),
        inputs=[{"id": str(index)} for index in range(5)],
        dry_run=False,
    )

    assert header["status"] == "EXPERIMENTAL_AWAITING_HUMAN_GOLD"
    assert header["score_eligible"] is False
    assert header["promoted"] is False
    assert header["holdout"] is False
    assert header["gold_dependency"]["required_independent_reviewers"] == 2
    assert "reference_candidate" in header["selection_leakage_guard"]


def test_selects_twenty_label_blind_image_candidates():
    manifest = json.loads(
        (
            ROOT
            / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json"
        ).read_text(encoding="utf-8")
    )
    selected = MODULE.select_inputs(manifest, ROOT, expected_count=20)
    assert len(selected) == 20
    assert all("reference_candidate" not in item for item in selected)
