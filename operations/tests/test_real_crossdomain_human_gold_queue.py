from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "benchmarks/gold-candidates/real-crossdomain-human-gold-v1-20260806"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_real_crossdomain_queue_is_frozen_without_answers_or_holdout() -> None:
    manifest_path = QUEUE / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = manifest["items"]
    assert manifest["status"] == "AWAITING_TWO_INDEPENDENT_REVIEWERS"
    assert manifest["holdout"] is False
    assert manifest["derived_page_count"] == 0
    assert manifest["independent_page_count"] == 24
    assert manifest["human_verified"] == 0
    assert manifest["score_eligible"] == 0
    assert len(items) == 24
    assert {item["corpus"] for item in items} == {"omnidocbench", "olmocr"}
    assert sum(item["corpus"] == "omnidocbench" for item in items) == 17
    assert sum(item["corpus"] == "olmocr" for item in items) == 7
    assert len({item["source_pdf_sha256"] for item in items}) == 24
    assert len({item["rendered_image_sha256"] for item in items}) == 24

    forbidden_item_keys = {
        "tests",
        "annotations",
        "reference_candidate",
        "model_output",
        "candidate_output",
        "gold",
    }
    for item in items:
        assert forbidden_item_keys.isdisjoint(item)
        assert item["score_eligible"] is False
        assert item["human_verified"] is False
        contract = item["review_contract"]
        assert contract["visible_text"] == ""
        assert contract["reading_order"] == []
        assert contract["formulas_latex"] == []
        assert contract["tables_markdown"] == []
        assert contract["images"] == []
        assert (ROOT / item["source_pdf"]).is_file()
        assert (ROOT / item["rendered_image"]).is_file()
        if item["corpus"] == "omnidocbench":
            assert (ROOT / item["source_asset_image"]).is_file()
            assert "source_asset_image_sha256" in item

    assert (QUEUE / "manifest.sha256").read_text(encoding="ascii").strip() == _sha256(manifest_path)
    workbench = (QUEUE / "review.html").read_text(encoding="utf-8")
    assert "review_contract" in workbench
    assert "本审阅者唯一身份（必填）" in workbench
    assert "reviewer_id:reviewer" in workbench
    assert "real-crossdomain-human-gold-upload" in workbench
    assert "上传当前 JSON 到本地 API" in workbench
    assert "公共测试答案" in workbench  # policy warning, not an answer payload
    assert "reference_candidate" not in workbench
    assert "model_output" not in workbench
    assert "\ufffd" not in workbench
