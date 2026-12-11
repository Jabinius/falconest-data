import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_picture_region_candidate_bundle_v2.py"
SPEC = importlib.util.spec_from_file_location("picture_candidate_bundle_v2", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def report_paths():
    reports = ROOT / "benchmarks" / "reports"
    return (
        reports / "florence-2-picture-semantics-fixed20-20260805.json",
        reports / "glm-ocr-picture-regions-text-fixed20-20260805.json",
        reports / "paddleocr-vl-picture-regions-fixed20-20260805.json",
    )


def test_bundle_aligns_fixed20_without_loading_gold_or_selecting():
    result = MODULE.build_bundle(*report_paths())

    assert result["item_count"] == 20
    assert result["candidate_provider_count"] == 3
    assert result["score_eligible"] is False
    assert result["promoted"] is False
    assert result["automatic_selection_performed"] is False
    assert result["gold_or_review_content_loaded"] is False
    assert result["reference_manifest_loaded"] is False
    assert all(item["selection"] is None for item in result["items"])
    assert all(len(item["candidates"]) == 3 for item in result["items"])
    assert all(
        {candidate["provider"] for candidate in item["candidates"]}
        == {"florence-2", "glm-ocr", "paddleocr-vl"}
        for item in result["items"]
    )


def test_bundle_fails_closed_on_result_hash_mismatch(tmp_path):
    florence, glm, paddle = report_paths()
    altered = json.loads(glm.read_text(encoding="utf-8"))
    altered["results"][0]["image_sha256"] = "0" * 64
    altered_path = tmp_path / "altered-glm.json"
    altered_path.write_text(json.dumps(altered), encoding="utf-8")

    with pytest.raises(ValueError, match="result image hash does not match"):
        MODULE.build_bundle(florence, altered_path, paddle)
