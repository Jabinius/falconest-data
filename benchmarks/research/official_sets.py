"""Local index of OmniDocBench reference sets used for formal comparisons."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OMNI_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "omnidocbench-v1.7"
HOLDOUT_PATH = (
    PROJECT_ROOT
    / "benchmarks"
    / "holdout"
    / "omnidocbench-round1-20260805"
    / "official-score"
    / "holdout-ground-truth.json"
)


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _sha256(path: Path) -> str | None:
    """Hash the exact local annotation file when no release hash is recorded."""

    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def official_omnidocbench_sets() -> list[dict[str, Any]]:
    """Return the locally available official GT manifests and their scope."""

    subset = _read(OMNI_ROOT / "subset-120.json")
    dataset = subset.get("dataset", {}) if isinstance(subset, dict) else {}
    revision = dataset.get("revision")
    annotation_sha256 = dataset.get("annotation_sha256")
    full = _read(OMNI_ROOT / "OmniDocBench.json")
    dev = _read(OMNI_ROOT / "dev-70.json")
    holdout = _read(HOLDOUT_PATH)
    holdout_sha256 = _sha256(HOLDOUT_PATH)

    def record(
        identifier: str,
        path: Path,
        split: str,
        data: Any,
        sha256: str | None = None,
    ) -> dict[str, Any]:
        official_split = split == "full"
        return {
            "id": identifier,
            "benchmark": "opendatalab/OmniDocBench",
            "dataset_source": dataset.get(
                "source", "https://huggingface.co/datasets/opendatalab/OmniDocBench"
            ),
            "release": dataset.get("release", "v1.7"),
            "revision": revision,
            "split": split,
            "annotation_source": "OmniDocBench official annotations",
            "official_split": official_split,
            "split_scope": (
                "official_full_dataset"
                if official_split
                else "local_frozen_subset_of_official_annotations"
            ),
            "annotation_path": str(path.relative_to(PROJECT_ROOT)).replace(
                "\\", "/"
            ),
            "annotation_sha256": sha256 or annotation_sha256,
            "page_count": len(data) if isinstance(data, list) else 0,
            "official_ground_truth": True,
            "formal_comparison_allowed": True,
            "official_leaderboard_claim_allowed": official_split,
            "evaluator": "OmniDocBench official end2end evaluator",
            "metrics": [
                "text_block.Edit_dist",
                "display_formula.CDM",
                "table.TEDS",
                "reading_order.Edit_dist",
            ],
        }

    return [
        record("omnidocbench-v1.7-full", OMNI_ROOT / "OmniDocBench.json", "full", full),
        record(
            "omnidocbench-v1.7-dev70",
            OMNI_ROOT / "dev-70.json",
            "dev",
            dev,
            "7cfb429de003e42754917af3cda731ca70299e3f1b4dc1686e7800a13e3b559a",
        ),
        record(
            "omnidocbench-v1.7-holdout50",
            HOLDOUT_PATH,
            "holdout",
            holdout,
            holdout_sha256,
        ),
    ]
