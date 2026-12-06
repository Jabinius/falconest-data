import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "score_picture_candidate_bundle_after_gold.py"
SPEC = importlib.util.spec_from_file_location("score_picture_after_gold", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def fixture(tmp_path: Path):
    manifest = tmp_path / "manifest.json"
    manifest_value = {
        "items": [
            {
                "id": "image-a",
                "axis": "image_semantics",
                "visual": {"sha256": "a" * 64},
            }
        ]
    }
    write(manifest, manifest_value)
    bundle = tmp_path / "bundle.json"
    write(
        bundle,
        {
            "schema_version": "2.0",
            "score_eligible": False,
            "promoted": False,
            "automatic_selection_performed": False,
            "gold_or_review_content_loaded": False,
            "items": [
                {
                    "id": "image-a",
                    "image_sha256": "a" * 64,
                    "candidates": [
                        {
                            "provider": "captioner",
                            "outputs": [
                                {"role": "caption", "text_or_structure": "Red chart"},
                                {"role": "visible_text", "text_or_structure": "TOTAL 42"},
                            ],
                        },
                        {
                            "provider": "ocr",
                            "outputs": [
                                {"role": "visible_text", "text_or_structure": "TOTAL 4Z"}
                            ],
                        },
                    ],
                }
            ],
        },
    )
    gold = tmp_path / "gold.json"
    write(
        gold,
        {
            "status": "VERIFIED",
            "human_verified": True,
            "score_eligible": True,
            "candidate_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "counts": {"expected": 1, "verified": 1, "unresolved": 0},
            "unresolved_items": [],
            "items": [
                {
                    "id": "image-a",
                    "axis": "image_semantics",
                    "visual": {"sha256": "a" * 64},
                    "gold": {
                        "literal_description": "Red chart",
                        "facts": ["red chart"],
                        "visible_text": "TOTAL 42",
                    },
                }
            ],
        },
    )
    return manifest, bundle, gold


def test_scores_only_diagnostics_and_does_not_select_provider(tmp_path):
    manifest, bundle, gold = fixture(tmp_path)
    result = MODULE.score(manifest, bundle, gold)

    by_provider = {item["provider"]: item for item in result["providers"]}
    assert by_provider["captioner"]["visible_text_exact_items"] == 1
    assert by_provider["captioner"]["mean_visible_text_cer"] == 0
    assert by_provider["captioner"]["mean_description_token_f1_diagnostic"] == 1
    assert by_provider["captioner"]["literal_fact_string_coverage_diagnostic"] == 1
    assert by_provider["ocr"]["mean_visible_text_cer"] > 0
    assert by_provider["ocr"]["semantic_accuracy_score"] is None
    assert result["semantic_accuracy_score"] is None
    assert result["automatic_provider_selection_performed"] is False
    assert result["score_eligible_for_full_image_semantics"] is False


def test_fails_closed_when_gold_is_not_verified(tmp_path):
    manifest, bundle, gold = fixture(tmp_path)
    value = json.loads(gold.read_text(encoding="utf-8"))
    value["human_verified"] = False
    write(gold, value)

    with pytest.raises(ValueError, match="Gold is incomplete"):
        MODULE.score(manifest, bundle, gold)


def test_fails_closed_on_image_hash_mismatch(tmp_path):
    manifest, bundle, gold = fixture(tmp_path)
    value = json.loads(bundle.read_text(encoding="utf-8"))
    value["items"][0]["image_sha256"] = "b" * 64
    write(bundle, value)

    with pytest.raises(ValueError, match="bundle image hash mismatch"):
        MODULE.score(manifest, bundle, gold)
