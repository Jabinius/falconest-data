from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "benchmarks/cases/omnidocbench-holdout50-frozen-20260805/case.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_holdout_case_is_sealed_without_gold_access() -> None:
    case = json.loads(CASE.read_text(encoding="utf-8", errors="strict"))
    source = Path(case["source_pdf"])
    assert case["status"] == "FROZEN_HOLDOUT_INPUT_SEALED"
    assert case["split"] == "holdout"
    assert case["holdout"] is True
    assert case["gold_opened"] is False
    assert case["annotations_accessed"] is False
    assert case["score_eligible"] is False
    assert case["page_count"] == 50
    assert len(case["pages"]) == 50
    assert len(PdfReader(str(source), strict=True).pages) == 50
    assert sha256(source) == case["source_pdf_sha256"]
    assert [page["output_page"] for page in case["pages"]] == list(range(1, 51))
    names = [page["prediction_name"] for page in case["pages"]]
    assert len(names) == len(set(names)) == 50


def test_holdout_case_source_page_hashes_are_still_exact() -> None:
    case = json.loads(CASE.read_text(encoding="utf-8", errors="strict"))
    dataset_root = ROOT / "benchmarks/external/omnidocbench-v1.7"
    for page in case["pages"]:
        assert sha256(dataset_root / page["source"]) == page["source_sha256"]
