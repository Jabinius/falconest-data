from __future__ import annotations

import json
from pathlib import Path

from scripts.summarize_human_gold_readiness import summarize


ROOT = Path(__file__).resolve().parents[1]


def test_human_gold_readiness_covers_expanded_structure_queue_and_stays_non_scoreable() -> None:
    result = summarize(
        ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json",
        ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json",
        ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/manifest.json",
    )
    assert result["status"] == "INFRASTRUCTURE_READY_HUMAN_REVIEWS_PENDING"
    assert result["unique_items"] == 73
    assert result["axis_counts"] == {
        "formula": 13,
        "table": 20,
        "reading_order": 20,
        "image_semantics": 20,
    }
    assert result["duplicate_image_items_removed_from_total"] == 0
    assert result["progress"] == {
        "human_verified_items": 0,
        "score_eligible_items": 0,
        "remaining_items": 73,
    }
    assert result["human_action_required"] is True
    assert result["holdout"] is False
    assert result["review_policy"]["model_vote_can_replace_human_gold"] is False
    assert all(item["exists"] for item in result["evidence"].values())
    assert "not a frozen holdout" in result["claim_boundary"]


def test_generated_human_gold_readiness_report_matches_live_summary() -> None:
    report = ROOT / "benchmarks/reports/human-gold-readiness-v1-20260805.json"
    value = json.loads(report.read_text(encoding="utf-8"))
    assert value["schema_version"] == "falconest-human-gold-readiness-1.1"
    assert value["unique_items"] == 73
    assert value["progress"]["score_eligible_items"] == 0
    assert value["infrastructure_ready"] is True
