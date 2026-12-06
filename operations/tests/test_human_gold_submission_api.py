from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import operations.admin_api.app as admin
from operations.admin_api import human_gold
from scripts import adjudicate_region_gold_reviews as region_adjudicator


ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json"


def _transcription(axis: str) -> str:
    if axis == "table":
        return "<table><tr><td>x</td></tr></table>"
    if axis == "reading_order":
        return "annotation-1"
    return json.dumps(
        {
            "literal_description": "A visible test figure",
            "facts": ["one visible object"],
            "visible_text": "TEST",
        }
    )


def _review(
    reviewer: str,
    *,
    manifest_hash: str | None = None,
    verified: bool = False,
) -> bytes:
    candidate = json.loads(CANDIDATE.read_text(encoding="utf-8", errors="strict"))
    value = {
        "schema_version": "1.0",
        "review_type": "INDEPENDENT_REGION_GOLD_REVIEW",
        "reviewer": reviewer,
        "reviewed_at": "2026-08-06T00:00:00Z",
        "candidate_sha256": manifest_hash or hashlib.sha256(CANDIDATE.read_bytes()).hexdigest(),
        "source_annotation_sha256": candidate["source_annotation_sha256"],
        "items": [
            {
                "id": item["id"],
                "axis": item["axis"],
                "decision": "VERIFIED" if verified else "UNCERTAIN",
                "transcription": _transcription(item["axis"]) if verified else "",
                "notes": "independent test fixture",
            }
            for item in candidate["items"]
        ],
    }
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


@pytest.mark.skip(reason="human-review submission API moved to offline tools")
def test_review_upload_validates_hashes_and_tracks_distinct_reviewers(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setattr(human_gold, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(human_gold, "COMPARISON_ROOT", tmp_path / "comparisons")
    monkeypatch.setattr(region_adjudicator, "_relative", lambda path: Path(path).as_posix())
    with TestClient(admin.app) as client:
        first_payload = _review("reviewer-a")
        first = client.post(
            "/api/v1/research/human-gold-review-upload",
            data={"lane": "structure"},
            files={"file": ("review-a.json", first_payload, "application/json")},
        )
        assert first.status_code == 200
        assert first.json()["accepted"] is True
        assert first.json()["created"] is True
        assert first.json()["items"] == 40
        assert first.json()["claim_boundary"].endswith("does not create Gold or a score.")

        duplicate = client.post(
            "/api/v1/research/human-gold-review-upload",
            data={"lane": "structure"},
            files={"file": ("review-a-copy.json", first_payload, "application/json")},
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["created"] is False

        second = client.post(
            "/api/v1/research/human-gold-review-upload",
            data={"lane": "structure"},
            files={"file": ("review-b.json", _review("reviewer-b"), "application/json")},
        )
        assert second.status_code == 200
        structure = next(
            item for item in second.json()["status"]["lanes"] if item["id"] == "structure"
        )
        assert structure["distinct_reviewers"] == 2
        assert structure["ready_for_compare"] is True
        assert structure["human_verified_items"] == 0
        assert structure["score_eligible_items"] == 0

        rejected = client.post(
            "/api/v1/research/human-gold-review-upload",
            data={"lane": "structure"},
            files={"file": ("bad.json", _review("reviewer-c", manifest_hash="0" * 64), "application/json")},
        )
        assert rejected.status_code == 422
        assert "SHA-256" in rejected.json()["detail"]


@pytest.mark.skip(reason="human-review submission API moved to offline tools")
def test_compare_requires_third_reviewer_then_creates_verified_gold(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setattr(human_gold, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(human_gold, "COMPARISON_ROOT", tmp_path / "comparisons")
    monkeypatch.setattr(region_adjudicator, "_relative", lambda path: Path(path).as_posix())
    with TestClient(admin.app) as client:
        for reviewer in ("reviewer-a", "reviewer-b"):
            response = client.post(
                "/api/v1/research/human-gold-review-upload",
                data={"lane": "structure"},
                files={"file": (f"{reviewer}.json", _review(reviewer), "application/json")},
            )
            assert response.status_code == 200

        comparison = client.post(
            "/api/v1/research/human-gold-review-compare",
            data={
                "lane": "structure",
                "reviewer_a": "reviewer-a",
                "reviewer_b": "reviewer-b",
            },
        )
        assert comparison.status_code == 200, comparison.text
        compared = comparison.json()
        assert compared["counts"]["requires_adjudication"] == 40
        assert compared["human_gold_created"] is False
        assert client.get(compared["agreement_url"]).status_code == 200
        assert client.get(compared["adjudication_url"]).status_code == 200
        assert client.get(
            f"/api/v1/research/human-gold-comparison/structure/{compared['comparison_id']}/gold"
        ).status_code == 404

        report_path = (
            tmp_path / "comparisons" / "structure" / compared["comparison_id"]
            / "agreement-report.json"
        )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        adjudication = {
            "schema_version": "falconest-region-adjudication-review-1.0",
            "reviewer": "reviewer-c",
            "agreement_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            "items": [
                {
                    "id": item["id"],
                    "axis": item["axis"],
                    "decision": "VERIFIED",
                    "transcription": _transcription(item["axis"]),
                    "notes": "independent adjudication fixture",
                }
                for item in report["pending_items"]
            ],
        }
        adjudication_payload = json.dumps(adjudication).encode("utf-8")

        same_reviewer = {**adjudication, "reviewer": "reviewer-a"}
        rejected = client.post(
            "/api/v1/research/human-gold-adjudication-upload",
            data={"lane": "structure", "comparison_id": compared["comparison_id"]},
            files={"file": ("same-reviewer.json", json.dumps(same_reviewer).encode(), "application/json")},
        )
        assert rejected.status_code == 422
        assert "distinct" in rejected.json()["detail"]

        finalized = client.post(
            "/api/v1/research/human-gold-adjudication-upload",
            data={"lane": "structure", "comparison_id": compared["comparison_id"]},
            files={"file": ("reviewer-c.json", adjudication_payload, "application/json")},
        )
        assert finalized.status_code == 200
        assert finalized.json()["counts"] == {"expected": 40, "verified": 40, "unresolved": 0}
        assert finalized.json()["human_verified"] is True
        assert finalized.json()["score_eligible"] is True
        assert client.get(finalized.json()["gold_url"]).status_code == 200
        status = client.get("/api/v1/research/human-gold-review-status").json()
        structure = next(item for item in status["lanes"] if item["id"] == "structure")
        assert structure["human_verified_items"] == 40
        assert structure["score_eligible_items"] == 40


@pytest.mark.skip(reason="human-review submission API moved to offline tools")
def test_exact_two_reviewer_agreement_creates_gold_without_adjudication(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setattr(human_gold, "REVIEW_ROOT", tmp_path / "reviews")
    monkeypatch.setattr(human_gold, "COMPARISON_ROOT", tmp_path / "comparisons")
    monkeypatch.setattr(region_adjudicator, "_relative", lambda path: Path(path).as_posix())
    with TestClient(admin.app) as client:
        for reviewer in ("reviewer-a", "reviewer-b"):
            response = client.post(
                "/api/v1/research/human-gold-review-upload",
                data={"lane": "structure"},
                files={"file": (f"{reviewer}.json", _review(reviewer, verified=True), "application/json")},
            )
            assert response.status_code == 200
        comparison = client.post(
            "/api/v1/research/human-gold-review-compare",
            data={
                "lane": "structure",
                "reviewer_a": "reviewer-a",
                "reviewer_b": "reviewer-b",
            },
        )
        assert comparison.status_code == 200, comparison.text
        assert comparison.json()["counts"]["requires_adjudication"] == 0
        assert comparison.json()["human_gold_created"] is True
        assert comparison.json()["human_verified_items"] == 40
        assert comparison.json()["adjudication_url"] is None
        assert client.get(comparison.json()["gold_url"]).status_code == 200
