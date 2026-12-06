import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_paddle_vllm_picture_regions_experiment.py"
SPEC = importlib.util.spec_from_file_location("paddle_picture_regions", SCRIPT)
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
    image_root = (
        ROOT
        / "benchmarks"
        / "gold-candidates"
        / "region-gold-assets-20260803"
    )
    selected = MODULE.select_inputs(manifest, image_root)

    assert len(selected) == 5
    assert all("reference_candidate" not in item for item in selected)
    assert all(Path(item["image_path"]).is_file() for item in selected)


def test_fixed_contract_is_pinned_and_non_scoring():
    assert MODULE.MODEL == "PaddlePaddle/PaddleOCR-VL-1.6"
    assert MODULE.MODEL_REVISION == "66317acc4c9fc17bd154591ce650735cd2855f3e"
    assert MODULE.OCR_PROMPT == "OCR:"
    assert MODULE.CHART_PROMPT == "Chart Recognition:"
    source = SCRIPT.read_text(encoding="utf-8")
    assert '"score_eligible": False' in source
    assert '"promoted": False' in source
    assert '"holdout": False' in source
    assert "reference_candidate" in source


def test_selects_twenty_label_blind_image_candidates():
    manifest = json.loads(
        (
            ROOT
            / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json"
        ).read_text(encoding="utf-8")
    )
    image_root = (
        ROOT
        / "benchmarks/gold-candidates/image-semantics-assets-20-20260804-v2"
    )
    selected = MODULE.select_inputs(manifest, image_root, expected_count=20)
    assert len(selected) == 20
    assert all("reference_candidate" not in item for item in selected)
