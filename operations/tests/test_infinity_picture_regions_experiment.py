import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_infinity_picture_regions_experiment.py"
SPEC = importlib.util.spec_from_file_location("infinity_picture_regions", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def test_fixed5_selection_excludes_reference_candidate():
    manifest_path = (
        ROOT / "benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    image_root = ROOT / "benchmarks/gold-candidates/region-gold-assets-20260803"
    selected = MODULE.select_inputs(manifest, image_root)

    assert len(selected) == 5
    assert all("reference_candidate" not in item for item in selected)
    assert all(Path(item["image_path"]).is_file() for item in selected)


def test_header_is_pinned_non_scoring_and_figure_semantics_are_out_of_scope():
    header = MODULE.build_header(
        Path("manifest.json"),
        Path("model"),
        [{"id": str(index)} for index in range(5)],
        False,
    )
    assert header["model"]["revision"] == MODULE.MODEL_REVISION
    assert header["model"]["weight_sha256"] == MODULE.WEIGHT_SHA256
    assert header["score_eligible"] is False
    assert header["promoted"] is False
    assert header["holdout"] is False
    assert "figure content empty" in header["claim_boundary"]
    assert "reference_candidate" in header["selection_leakage_guard"]
