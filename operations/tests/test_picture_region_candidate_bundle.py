import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_picture_region_candidate_bundle.py"
SPEC = importlib.util.spec_from_file_location("picture_candidate_bundle", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def test_bundle_aligns_three_candidates_without_selecting():
    reports = ROOT / "benchmarks" / "reports"
    result = MODULE.build_bundle(
        reports / "florence-2-picture-semantics-fixed5-20260803.json",
        reports / "glm-ocr-picture-regions-text-fixed5-20260803.json",
        reports / "paddleocr-vl-picture-regions-fixed5-20260803.json",
        reports / "infinity-parser2-flash-picture-regions-fixed5-20260804.json",
    )

    assert result["item_count"] == 5
    assert result["candidate_provider_count"] == 4
    assert result["score_eligible"] is False
    assert result["promoted"] is False
    assert result["automatic_selection_performed"] is False
    assert result["gold_or_review_content_loaded"] is False
    assert all(item["selection"] is None for item in result["items"])
    assert all(len(item["candidates"]) == 4 for item in result["items"])
    assert all(
        len({candidate["provider"] for candidate in item["candidates"]}) == 4
        for item in result["items"]
    )
