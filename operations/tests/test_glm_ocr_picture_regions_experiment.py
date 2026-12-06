import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_glm_ocr_picture_regions_experiment.py"
SPEC = importlib.util.spec_from_file_location("glm_picture_regions", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def test_fixed5_selection_excludes_reference_candidate():
    manifest = json.loads(
        (
            ROOT
            / "benchmarks"
            / "gold-candidates"
            / "region-gold-candidates-15-20260803.json"
        ).read_text(encoding="utf-8")
    )
    selected = MODULE.select_inputs(manifest, ROOT)

    assert len(selected) == 5
    assert all("reference_candidate" not in item for item in selected)
    assert all(Path(item["image_path"]).is_file() for item in selected)


def test_fixed_contract_is_non_scoring_and_native_transformers():
    assert MODULE.PROMPT == "Text Recognition:"
    assert MODULE.MODEL_REVISION == "ca5d8b3e287e52589e37c28385d9655ee4372f9d"
    source = SCRIPT.read_text(encoding="utf-8")
    assert '"score_eligible": False' in source
    assert '"promoted": False' in source
    assert '"trust_remote_code": False' in source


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
