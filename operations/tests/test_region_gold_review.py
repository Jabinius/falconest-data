from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.compile_region_gold_reviews import compile_reviews
from scripts.render_region_gold_review import build_payload, render


ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = ROOT / "benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"


def test_region_candidate_manifest_has_three_strict_axes() -> None:
    candidate = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    assert candidate["status"] == "AWAITING_INDEPENDENT_HUMAN_REVIEW"
    assert candidate["human_verified"] is False
    assert candidate["score_eligible"] is False
    assert candidate["holdout"] is False
    assert candidate["item_count"] == 15
    assert candidate["axis_counts"] == {
        "table": 5,
        "reading_order": 5,
        "image_semantics": 5,
    }
    assert {item["axis"] for item in candidate["items"]} == {
        "table",
        "reading_order",
        "image_semantics",
    }
    for item in candidate["items"]:
        asset = ROOT / item["visual"]["path"]
        assert asset.is_file()
        assert hashlib.sha256(asset.read_bytes()).hexdigest() == item["visual"]["sha256"]


def test_region_review_page_embeds_every_visual_and_boundaries(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    assert len(payload["items"]) == 15
    output = render(CANDIDATES, tmp_path / "review.html")
    text = output.read_text(encoding="utf-8")
    assert text.count("data:image/jpeg;base64,") == 15
    assert "不是 holdout" in text
    assert "INDEPENDENT_REGION_GOLD_REVIEW" in text
    assert "不会自动晋级任何工具" in text
    assert "�" not in text


def review(payload: dict, reviewer: str) -> dict:
    items = []
    for item in payload["items"]:
        if item["axis"] == "table":
            transcription = "<table><tr><td>A</td></tr></table>"
        elif item["axis"] == "reading_order":
            transcription = "1, 2, 3"
        else:
            transcription = json.dumps(
                {
                    "literal_description": "A visible diagram",
                    "facts": ["one arrow", "two labels"],
                    "visible_text": "A B",
                }
            )
        items.append(
            {
                "id": item["id"],
                "axis": item["axis"],
                "decision": "VERIFIED",
                "transcription": transcription,
                "notes": "",
            }
        )
    return {
        "schema_version": "1.0",
        "review_type": "INDEPENDENT_REGION_GOLD_REVIEW",
        "reviewer": reviewer,
        "candidate_sha256": payload["candidate_sha256"],
        "source_annotation_sha256": payload["source_annotation_sha256"],
        "items": items,
    }


def test_region_review_compiler_requires_independent_axis_consensus(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    paths = []
    for reviewer in ("reviewer-a", "reviewer-b"):
        path = tmp_path / f"{reviewer}.json"
        path.write_text(json.dumps(review(payload, reviewer)), encoding="utf-8")
        paths.append(path)
    result = compile_reviews(CANDIDATES, paths)
    assert result["status"] == "HUMAN_VERIFIED_CONSENSUS"
    assert result["resolved_items"] == 15
    assert result["score_eligible"] is True

    changed = review(payload, "reviewer-b")
    changed["items"][0]["transcription"] = "<table><tr><td>B</td></tr></table>"
    paths[1].write_text(json.dumps(changed), encoding="utf-8")
    result = compile_reviews(CANDIDATES, paths)
    assert result["status"] == "NEEDS_ADJUDICATION"
    assert result["resolved_items"] == 14
    assert result["score_eligible"] is False


def test_region_review_compiler_rejects_duplicate_reviewer(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    paths = []
    for index in range(2):
        path = tmp_path / f"review-{index}.json"
        path.write_text(json.dumps(review(payload, "same-person")), encoding="utf-8")
        paths.append(path)
    with pytest.raises(ValueError, match="distinct"):
        compile_reviews(CANDIDATES, paths)
