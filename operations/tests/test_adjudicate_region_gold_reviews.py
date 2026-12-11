from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "adjudicate_region_gold_reviews.py"
SPEC = importlib.util.spec_from_file_location("region_review_adjudicator", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    MODULE.ROOT = tmp_path
    visual_a = tmp_path / "assets" / "a.jpg"
    visual_b = tmp_path / "assets" / "b.jpg"
    visual_a.parent.mkdir()
    visual_a.write_bytes(b"jpeg-a")
    visual_b.write_bytes(b"jpeg-b")
    source_hash = "a" * 64
    candidates = tmp_path / "candidates.json"
    _write(
        candidates,
        {
            "source_annotation_sha256": source_hash,
            "items": [
                {
                    "id": "table-a",
                    "axis": "table",
                    "page_id": "page-a",
                    "visual": {
                        "path": "assets/a.jpg",
                        "sha256": hashlib.sha256(b"jpeg-a").hexdigest(),
                    },
                },
                {
                    "id": "image-b",
                    "axis": "image_semantics",
                    "page_id": "page-b",
                    "visual": {
                        "path": "assets/b.jpg",
                        "sha256": hashlib.sha256(b"jpeg-b").hexdigest(),
                    },
                },
            ],
        },
    )
    candidate_hash = hashlib.sha256(candidates.read_bytes()).hexdigest()

    def review(path: Path, reviewer: str, image_fact: str) -> None:
        _write(
            path,
            {
                "schema_version": "1.0",
                "review_type": "INDEPENDENT_REGION_GOLD_REVIEW",
                "reviewer": reviewer,
                "candidate_sha256": candidate_hash,
                "source_annotation_sha256": source_hash,
                "items": [
                    {
                        "id": "table-a",
                        "axis": "table",
                        "decision": "VERIFIED",
                        "transcription": "<table> <tr><td>A</td></tr> </table>",
                    },
                    {
                        "id": "image-b",
                        "axis": "image_semantics",
                        "decision": "VERIFIED",
                        "transcription": json.dumps(
                            {
                                "literal_description": "A visible chart",
                                "facts": [image_fact],
                                "visible_text": "A",
                            }
                        ),
                    },
                ],
            },
        )

    review_a = tmp_path / "review-a.json"
    review_b = tmp_path / "review-b.json"
    review(review_a, "reviewer-a", "one bar")
    review(review_b, "reviewer-b", "two bars")
    return candidates, review_a, review_b


def test_compare_accepts_canonical_agreement_and_builds_adjudication(tmp_path: Path) -> None:
    candidates, review_a, review_b = _fixture(tmp_path)
    output = tmp_path / "comparison"
    result = MODULE.compare(candidates, review_a, review_b, output)
    assert result["status"] == "AWAITING_ADJUDICATION"
    assert result["canonical_agreements"] == 1
    assert result["requires_adjudication"] == 1
    report = json.loads((output / "agreement-report.json").read_text(encoding="utf-8"))
    assert report["agreed_items"][0]["axis"] == "table"
    assert report["score_eligible"] is False
    page = (output / "adjudication.html").read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in page
    assert "不是 holdout" not in page
    assert "开发集" not in page
    assert "模型多数票" in page
    assert "�" not in page


def test_compare_rejects_same_reviewer_case_insensitively(tmp_path: Path) -> None:
    candidates, review_a, review_b = _fixture(tmp_path)
    value = json.loads(review_b.read_text(encoding="utf-8"))
    value["reviewer"] = "Reviewer-A"
    _write(review_b, value)
    with pytest.raises(ValueError, match="must be distinct"):
        MODULE.compare(candidates, review_a, review_b, tmp_path / "comparison")


def test_finalize_requires_distinct_third_reviewer_and_scopes_gold(tmp_path: Path) -> None:
    candidates, review_a, review_b = _fixture(tmp_path)
    output = tmp_path / "comparison"
    MODULE.compare(candidates, review_a, review_b, output)
    report_path = output / "agreement-report.json"
    adjudication = tmp_path / "adjudication.json"
    _write(
        adjudication,
        {
            "schema_version": "falconest-region-adjudication-review-1.0",
            "reviewer": "reviewer-c",
            "agreement_report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
            "items": [
                {
                    "id": "image-b",
                    "axis": "image_semantics",
                    "decision": "VERIFIED",
                    "transcription": json.dumps(
                        {
                            "literal_description": "A visible chart",
                            "facts": ["one bar"],
                            "visible_text": "A",
                        }
                    ),
                    "notes": "source crop is clear",
                }
            ],
        },
    )
    gold_path = tmp_path / "gold.json"
    gold = MODULE.finalize(report_path, adjudication, gold_path)
    assert gold["status"] == "VERIFIED"
    assert gold["counts"] == {"expected": 2, "verified": 2, "unresolved": 0}
    assert gold["human_verified"] is True
    assert gold["score_eligible"] is True
    assert gold["automatic_model_replacement_allowed"] is False
    assert gold["holdout"] is False
    assert "not holdout evidence" in gold["claim_boundary"]

    value = json.loads(adjudication.read_text(encoding="utf-8"))
    value["reviewer"] = "reviewer-a"
    _write(adjudication, value)
    with pytest.raises(ValueError, match="must be distinct"):
        MODULE.finalize(report_path, adjudication, tmp_path / "rejected.json")
