from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from operations.admin_api.app import app
from operations.admin_api import real_crossdomain_gold as lane


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmarks/gold-candidates/real-crossdomain-human-gold-v1-20260806/manifest.json"


def _contract(text: str = "") -> dict[str, object]:
    return {
        "visible_text": text,
        "reading_order": [],
        "rtl_notes": "",
        "formulas_latex": [],
        "tables_markdown": [],
        "images": [],
        "layout_notes": "",
    }


def _payload(reviewer: str, first_text: str = "") -> bytes:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    items = [
        {"id": item["id"], "review_contract": _contract(first_text if index == 0 else "")}
        for index, item in enumerate(manifest["items"])
    ]
    value = {
        "schema_version": "real-crossdomain-human-gold-review-submission-1.0",
        "queue_manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "reviewer_id": reviewer,
        "independent": True,
        "items": items,
    }
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def test_real_crossdomain_submission_rejects_bad_hash_and_incomplete_queue() -> None:
    bad = json.loads(_payload("reviewer-a"))
    bad["queue_manifest_sha256"] = "0" * 64
    with pytest.raises(lane.ReviewValidationError, match="SHA-256"):
        lane.validate_submission(json.dumps(bad).encode())
    incomplete = json.loads(_payload("reviewer-a"))
    incomplete["items"] = incomplete["items"][:-1]
    with pytest.raises(lane.ReviewValidationError, match="完整覆盖"):
        lane.validate_submission(json.dumps(incomplete).encode())


def test_real_crossdomain_submission_rejects_unknown_top_level_and_item_fields() -> None:
    top_level = json.loads(_payload("reviewer-a"))
    top_level["model_output"] = "must not be accepted"
    with pytest.raises(lane.ReviewValidationError, match="额外字段"):
        lane.validate_submission(json.dumps(top_level, ensure_ascii=False).encode())
    item_field = json.loads(_payload("reviewer-a"))
    item_field["items"][0]["reference_candidate"] = "must not be accepted"
    with pytest.raises(lane.ReviewValidationError, match="额外字段"):
        lane.validate_submission(json.dumps(item_field, ensure_ascii=False).encode())


def test_real_crossdomain_exact_agreement_creates_development_gold(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(lane, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(lane, "COMPARISON_ROOT", tmp_path / "comparisons")
    lane.store_submission(_payload("reviewer-a"))
    lane.store_submission(_payload("reviewer-b"))
    result = lane.compare_submissions("reviewer-a", "reviewer-b")
    assert result["counts"]["requires_adjudication"] == 0
    assert result["human_gold_created"] is True
    assert result["score_eligible_items"] == 24
    assert lane.status()["human_verified_items"] == 24


def test_real_crossdomain_disagreement_requires_distinct_third_adjudicator(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(lane, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(lane, "COMPARISON_ROOT", tmp_path / "comparisons")
    lane.store_submission(_payload("reviewer-a"))
    lane.store_submission(_payload("reviewer-b", "different independent transcription"))
    result = lane.compare_submissions("reviewer-a", "reviewer-b")
    assert result["counts"]["requires_adjudication"] == 1
    comparison_root = tmp_path / "comparisons" / lane.LANE / result["comparison_id"]
    report = json.loads((comparison_root / "agreement-report.json").read_text(encoding="utf-8"))
    adjudication = {
        "schema_version": "real-crossdomain-human-gold-adjudication-1.0",
        "comparison_id": result["comparison_id"],
        "queue_manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "reviewer_id": "reviewer-c",
        "items": [{"id": row["id"], "review_contract": _contract("adjudicated") } for row in report["pending_items"]],
    }
    same_reviewer = {**adjudication, "reviewer_id": "reviewer-a"}
    with pytest.raises(lane.ReviewValidationError, match="第三人"):
        lane.finalize_adjudication(result["comparison_id"], json.dumps(same_reviewer).encode())
    finalized = lane.finalize_adjudication(result["comparison_id"], json.dumps(adjudication).encode())
    assert finalized["gold"]["human_verified"] is True
    assert finalized["gold"]["score_eligible"] is True
    assert finalized["gold"]["counts"] == {"expected": 24, "verified": 24, "unresolved": 0}


@pytest.mark.skip(reason="human-review submission API moved to offline tools")
def test_real_crossdomain_api_upload_and_status_are_local_and_non_scoreable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(lane, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(lane, "COMPARISON_ROOT", tmp_path / "comparisons")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/research/real-crossdomain-human-gold-upload",
            files={"file": ("reviewer-a.json", _payload("reviewer-a"), "application/json")},
        )
        assert response.status_code == 200, response.text
        assert response.json()["accepted"] is True
        assert response.json()["items"] == 24
        status = client.get("/api/v1/research/real-crossdomain-human-gold-status")
        assert status.status_code == 200
        assert status.json()["human_verified_items"] == 0
        assert status.json()["score_eligible_items"] == 0
