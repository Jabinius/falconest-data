from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
OMNIDOC_SUBSET = (
    ROOT
    / "benchmarks"
    / "external"
    / "omnidocbench-v1.7"
    / "subset-120.json"
)
OLMOCR_SUBSET = (
    ROOT / "benchmarks" / "external" / "olmocr-bench" / "subset-21.json"
)


def test_omnidocbench_subset_is_stratified_and_split_without_feature_holes() -> None:
    if not OMNIDOC_SUBSET.is_file():
        pytest.skip("The research-only OmniDocBench subset is not downloaded.")
    manifest = json.loads(OMNIDOC_SUBSET.read_text(encoding="utf-8"))
    items = manifest["items"]
    assert len(items) == 120
    assert len({item["id"] for item in items}) == 120
    assert sum(item["split"] == "dev" for item in items) == 70
    assert sum(item["split"] == "holdout" for item in items) == 50

    all_coverage = manifest["coverage"]["all"]
    for feature, target in manifest["selection"]["targets"].items():
        assert all_coverage.get(feature, 0) >= target

    prefixes = (
        "source:",
        "language:",
        "layout:",
        "subset:",
        "content:",
        "special:",
    )
    dev_coverage = manifest["coverage"]["dev"]
    holdout_coverage = manifest["coverage"]["holdout"]
    for feature, count in all_coverage.items():
        if count >= 2 and feature.startswith(prefixes):
            assert dev_coverage.get(feature, 0) >= 1
            assert holdout_coverage.get(feature, 0) >= 1


def test_olmocr_subset_is_balanced_and_holdout_is_frozen() -> None:
    if not OLMOCR_SUBSET.is_file():
        pytest.skip("The research-only olmOCR-bench subset is not downloaded.")
    manifest = json.loads(OLMOCR_SUBSET.read_text(encoding="utf-8"))
    items = manifest["items"]
    categories = set(manifest["categories"])

    assert len(items) == 21
    assert len({item["id"] for item in items}) == 21
    assert len(categories) == 7
    assert sum(item["split"] == "dev" for item in items) == 14
    assert sum(item["split"] == "holdout" for item in items) == 7

    for category in categories:
        category_items = [item for item in items if item["category"] == category]
        assert len(category_items) == 3
        assert sum(item["split"] == "holdout" for item in category_items) == 1
        assert set().union(*(set(item["test_types"]) for item in category_items))

    old_scan_types = set().union(
        *(
            set(item["test_types"])
            for item in items
            if item["category"] == "old_scans"
        )
    )
    assert old_scan_types >= {"present", "order", "absent"}

    holdout_ids = sorted(
        item["id"] for item in items if item["split"] == "holdout"
    )
    holdout_digest = hashlib.sha256(
        ("\n".join(holdout_ids) + "\n").encode("utf-8")
    ).hexdigest()
    assert holdout_digest == manifest["selection"]["holdout_ids_sha256"]
