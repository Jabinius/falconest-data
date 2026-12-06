from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/human-gold-review-center-v1-20260806.json"
HTML = ROOT / "benchmarks/gold-candidates/human-gold-review-center-v1-20260806.html"


def test_human_gold_review_center_is_hash_bound_and_non_scoreable() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    assert report["status"] == "HUMAN_ACTION_REQUIRED"
    assert report["total_items"] == 73
    assert report["verified_items"] == 0
    assert report["score_eligible_items"] == 0
    assert report["hard_gates"]["model_vote_can_replace_human"] is False
    assert report["hard_gates"]["development_gold_is_holdout"] is False
    assert {lane["id"]: lane["items"] for lane in report["lanes"]} == {
        "formula": 13,
        "structure": 40,
        "image_semantics": 20,
    }
    for lane in report["lanes"]:
        manifest = ROOT / lane["manifest"]
        workbench = ROOT / lane["workbench"]
        assert hashlib.sha256(manifest.read_bytes()).hexdigest() == lane["manifest_sha256"]
        assert hashlib.sha256(workbench.read_bytes()).hexdigest() == lane["workbench_sha256"]
        assert lane["manifest_sha256"] in workbench.read_text(encoding="utf-8")
        assert lane["valid_independent_reviews"] == 0
        assert lane["score_eligible_items"] == 0
    html_text = HTML.read_text(encoding="utf-8", errors="strict")
    assert "当前 0/73 已核验，0 项可计分" in html_text
    assert "禁止模型投票替代人工" in html_text
    assert "/api/v1/research/human-gold-review-compare" in html_text
    assert "/api/v1/research/human-gold-adjudication-upload" in html_text
    assert html_text.count("比对两份完整提交") == 3
    assert html_text.count("上传第三人裁决并生成 Gold") == 3
    assert "\ufffd" not in html_text
