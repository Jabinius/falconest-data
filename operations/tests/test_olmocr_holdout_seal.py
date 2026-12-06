from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.seal_olmocr_holdout_round import seal


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _round(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    prediction = tmp_path / "prediction.md"
    prediction.write_text("sealed output", encoding="utf-8")
    run_dir = tmp_path / "run"
    _write(
        run_dir / "raw" / "conversion-route.json",
        {
            "selected": "paddleocr-vl",
            "gold_used": False,
            "scan_profile": {"scan_candidate_pages": [1]},
        },
    )
    policy = tmp_path / "policy.json"
    _write(
        policy,
        {
            "policy_id": "test-round",
            "status": "FROZEN_BEFORE_HOLDOUT",
            "expected": {"documents": 1, "fact_tests": 1},
            "claim_boundary": "test only",
        },
    )
    experiment = tmp_path / "experiment.json"
    _write(
        experiment,
        {
            "status": "COMPLETED",
            "split": "holdout",
            "frozen_policy_sha256": _sha256(policy),
            "records": [
                {
                    "id": "page-1",
                    "category": "old_scans",
                    "output": str(prediction),
                    "run_dir": str(run_dir),
                    "status": "NEEDS_REVIEW",
                }
            ],
        },
    )
    report = tmp_path / "report.json"
    _write(
        report,
        {
            "summary": {
                "expected_pages": 1,
                "missing_page_count": 0,
                "invalid_utf8_page_count": 0,
                "total_tests": 1,
                "passed": 0,
                "score": 0.0,
                "evaluation_error_count": 0,
            }
        },
    )
    return policy, experiment, report, tmp_path / "seal.json", prediction


def test_seal_records_prediction_hash_and_failed_acceptance(tmp_path: Path) -> None:
    policy, experiment, report, output, prediction = _round(tmp_path)
    result = seal(policy, experiment, report, output)
    assert result["status"] == "SEALED_FAILED_ACCEPTANCE"
    assert result["predictions"][0]["sha256"] == _sha256(prediction)
    assert result["acceptance"]["passed"] is False
    assert output.is_file()


def test_seal_rejects_policy_changed_after_conversion(tmp_path: Path) -> None:
    policy, experiment, report, output, _prediction = _round(tmp_path)
    policy.write_text(policy.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="policy hash"):
        seal(policy, experiment, report, output)
