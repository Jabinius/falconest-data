from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.compile_formula_gold_reviews import compile_reviews
from scripts.render_formula_gold_review import build_payload, render


ROOT = Path(__file__).resolve().parents[2]
CANDIDATES = ROOT / "benchmarks" / "gold-candidates" / "linear-algebra-formula-failures-5p-20260803.json"


def test_formula_review_payload_embeds_all_regions_with_hashes() -> None:
    payload = build_payload(CANDIDATES)
    assert payload["candidate_sha256"] == hashlib.sha256(CANDIDATES.read_bytes()).hexdigest()
    assert len(payload["items"]) == 5
    assert len({item["id"] for item in payload["items"]}) == 5
    assert all(item["crop_data_url"].startswith("data:image/png;base64,") for item in payload["items"])
    assert all(len(item["crop_sha256"]) == 64 for item in payload["items"])


def test_formula_review_html_keeps_candidates_non_scoreable(tmp_path: Path) -> None:
    output = render(CANDIDATES, tmp_path / "review.html")
    text = output.read_text(encoding="utf-8")
    assert "至少两名不同审阅者" in text
    assert "不会自动晋级候选" in text
    assert "INDEPENDENT_FORMULA_TRANSCRIPTION" in text
    assert text.count("data:image/png;base64,") == 5
    assert "�" not in text


def _review(payload: dict, reviewer: str, transcription: str = "x+y") -> dict:
    return {
        "schema_version": "1.0",
        "review_type": "INDEPENDENT_FORMULA_TRANSCRIPTION",
        "reviewer": reviewer,
        "review_round": "independent-1",
        "reviewed_at": "2026-08-03T00:00:00Z",
        "candidate_manifest": payload["candidate_manifest"],
        "candidate_sha256": payload["candidate_sha256"],
        "source_sha256": payload["source_sha256"],
        "diagnostic_pdf_sha256": payload["diagnostic_pdf_sha256"],
        "items": [
            {"id": item["id"], "decision": "VERIFIED", "transcription": transcription, "notes": ""}
            for item in payload["items"]
        ],
    }


def test_compile_formula_reviews_requires_exact_independent_consensus(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    paths = []
    for reviewer in ("reviewer-a", "reviewer-b"):
        path = tmp_path / f"{reviewer}.json"
        path.write_text(json.dumps(_review(payload, reviewer)), encoding="utf-8")
        paths.append(path)
    result = compile_reviews(CANDIDATES, paths)
    assert result["status"] == "HUMAN_VERIFIED_CONSENSUS"
    assert result["resolved_items"] == 5
    assert result["score_eligible"] is True

    changed = _review(payload, "reviewer-b", "x-y")
    paths[1].write_text(json.dumps(changed), encoding="utf-8")
    result = compile_reviews(CANDIDATES, paths)
    assert result["status"] == "NEEDS_ADJUDICATION"
    assert result["resolved_items"] == 0
    assert result["score_eligible"] is False


def test_compile_formula_reviews_rejects_duplicate_reviewer(tmp_path: Path) -> None:
    payload = build_payload(CANDIDATES)
    paths = []
    for index in range(2):
        path = tmp_path / f"review-{index}.json"
        path.write_text(json.dumps(_review(payload, "same-person")), encoding="utf-8")
        paths.append(path)
    with pytest.raises(ValueError, match="distinct"):
        compile_reviews(CANDIDATES, paths)
