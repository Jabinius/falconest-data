from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "adjudicate_formula_multi_expert_reviews.py"
)
SPEC = importlib.util.spec_from_file_location("formula_review_adjudicator", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    MODULE.ROOT = tmp_path
    crop_a = tmp_path / "assets" / "a.png"
    crop_b = tmp_path / "assets" / "b.png"
    crop_a.parent.mkdir()
    crop_a.write_bytes(b"png-a")
    crop_b.write_bytes(b"png-b")
    manifest = tmp_path / "manifest.json"
    _write(
        manifest,
        {
            "source_sha256": "source",
            "items": [
                {
                    "job_id": "job-a",
                    "block_id": "p1-b1",
                    "page": 1,
                    "kind": "block",
                    "crop": "assets/a.png",
                    "crop_sha256": hashlib.sha256(b"png-a").hexdigest(),
                },
                {
                    "job_id": "job-b",
                    "block_id": "p2-b1",
                    "page": 2,
                    "kind": "inline",
                    "crop": "assets/b.png",
                    "crop_sha256": hashlib.sha256(b"png-b").hexdigest(),
                },
            ],
        },
    )
    manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()

    def review(path: Path, reviewer: str, second: str) -> None:
        _write(
            path,
            {
                "schema_version": "falconest-formula-independent-review-1.0",
                "reviewer": reviewer,
                "candidate_manifest_sha256": manifest_sha,
                "source_sha256": "source",
                "items": [
                    {
                        "job_id": "job-a",
                        "decision": "VERIFIED",
                        "transcription": "x+y",
                    },
                    {
                        "job_id": "job-b",
                        "decision": "VERIFIED",
                        "transcription": second,
                    },
                ],
            },
        )

    review_a = tmp_path / "review-a.json"
    review_b = tmp_path / "review-b.json"
    review(review_a, "reviewer-a", "x-y")
    review(review_b, "reviewer-b", "x+y")
    return manifest, review_a, review_b


def test_compare_accepts_only_exact_verified_agreement(tmp_path: Path) -> None:
    manifest, review_a, review_b = _fixture(tmp_path)
    output = tmp_path / "comparison"
    MODULE.compare(manifest, review_a, review_b, output)
    report = json.loads(
        (output / "agreement-report.json").read_text(encoding="utf-8")
    )
    assert report["status"] == "AWAITING_ADJUDICATION"
    assert report["counts"] == {
        "items": 2,
        "exact_agreements": 1,
        "requires_adjudication": 1,
    }
    assert report["agreed_items"][0]["gold_latex"] == "x+y"
    assert report["pending_items"][0]["job_id"] == "job-b"
    assert report["score_eligible"] is False
    assert "data:image/png;base64," in (output / "adjudication.html").read_text(
        encoding="utf-8"
    )


def test_reviewers_and_adjudicator_must_be_distinct(tmp_path: Path) -> None:
    manifest, review_a, review_b = _fixture(tmp_path)
    value = json.loads(review_b.read_text(encoding="utf-8"))
    value["reviewer"] = "Reviewer-A"
    _write(review_b, value)
    with pytest.raises(ValueError, match="must be distinct"):
        MODULE.compare(manifest, review_a, review_b, tmp_path / "comparison")


def test_finalize_requires_third_reviewer_and_emits_scoped_gold(
    tmp_path: Path,
) -> None:
    manifest, review_a, review_b = _fixture(tmp_path)
    output = tmp_path / "comparison"
    MODULE.compare(manifest, review_a, review_b, output)
    report_path = output / "agreement-report.json"
    adjudication = tmp_path / "adjudication.json"
    _write(
        adjudication,
        {
            "schema_version": "falconest-formula-adjudication-review-1.0",
            "reviewer": "reviewer-c",
            "agreement_report_sha256": hashlib.sha256(
                report_path.read_bytes()
            ).hexdigest(),
            "items": [
                {
                    "job_id": "job-b",
                    "decision": "VERIFIED",
                    "transcription": "x-y",
                    "notes": "source image is clear",
                }
            ],
        },
    )
    gold_path = tmp_path / "gold.json"
    gold = MODULE.finalize(report_path, adjudication, gold_path)
    assert gold["status"] == "VERIFIED"
    assert gold["counts"] == {"expected": 2, "verified": 2, "unresolved": 0}
    assert gold["score_eligible"] is True
    assert gold["automatic_model_replacement_allowed"] is False
    assert "not holdout evidence" in gold["claim_boundary"]
