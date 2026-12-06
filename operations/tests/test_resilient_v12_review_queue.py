import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
QUEUE = (
    ROOT
    / "benchmarks"
    / "gold-candidates"
    / "resilient-v1.2-human-review-20260804"
)


def test_review_queue_is_non_scoring_and_all_assets_are_hash_bound() -> None:
    manifest = json.loads((QUEUE / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["status"] == "AWAITING_TWO_INDEPENDENT_REVIEWERS"
    assert manifest["score_eligible"] is False
    assert manifest["holdout"] is False
    assert manifest["counts"] == {
        "formula": 10,
        "text_supplement": 6,
        "total": 16,
    }
    assert manifest["review_policy"]["independent_reviewers_required"] == 2
    assert manifest["review_policy"]["automatic_promotion"] is False
    for item in manifest["items"]:
        relative = item.get("crop") or item.get("source_page_image")
        asset = ROOT / relative
        expected = item.get("crop_sha256") or item.get("source_page_sha256")
        assert asset.is_file()
        assert hashlib.sha256(asset.read_bytes()).hexdigest() == expected


def test_review_queue_covers_residuals_repairs_page26_and_supplements() -> None:
    manifest = json.loads((QUEUE / "manifest.json").read_text(encoding="utf-8"))
    formulas = [item for item in manifest["items"] if item["kind"] == "formula"]
    supplements = [
        item for item in manifest["items"] if item["kind"] == "text_supplement"
    ]

    assert {8, 17}.issubset({item["page"] for item in formulas})
    assert sum(item["page"] == 26 for item in formulas) == 5
    assert any(item["formula_repairs"] for item in formulas)
    assert [item["page"] for item in supplements] == [6, 8, 18, 26, 56, 88]


def test_review_html_is_utf8_self_contained_and_requires_manual_export() -> None:
    page = (QUEUE / "review.html").read_text(encoding="utf-8", errors="strict")

    assert "\ufffd" not in page
    assert "不自动生成或晋级 Gold" in page
    assert page.count("data:image/png;base64,") == 16
    assert "candidate_hidden_until_manual_expansion" in page
    assert "resilient-v12-review-" in page
