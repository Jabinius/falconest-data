from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def seal(
    policy_path: Path,
    experiment_path: Path,
    report_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    policy = _read(policy_path)
    experiment = _read(experiment_path)
    report = _read(report_path)
    if policy.get("status") != "FROZEN_BEFORE_HOLDOUT":
        raise ValueError("policy was not frozen before holdout")
    if experiment.get("split") != "holdout":
        raise ValueError("experiment is not a holdout run")
    if experiment.get("status") != "COMPLETED":
        raise ValueError("holdout conversion did not complete")
    if experiment.get("frozen_policy_sha256") != _sha256(policy_path):
        raise ValueError("experiment policy hash does not match current policy")
    expected = int(policy.get("expected", {}).get("documents") or 0)
    records = experiment.get("records")
    if not isinstance(records, list) or len(records) != expected:
        raise ValueError("prediction record count does not match frozen policy")
    predictions: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    for record in records:
        prediction = Path(str(record.get("output") or ""))
        if not prediction.is_file():
            raise ValueError(f"missing sealed prediction: {prediction}")
        predictions.append(
            {
                "id": record.get("id"),
                "category": record.get("category"),
                "path": str(prediction),
                "bytes": prediction.stat().st_size,
                "sha256": _sha256(prediction),
                "status": record.get("status"),
            }
        )
        route_path = Path(str(record.get("run_dir") or "")) / "raw" / "conversion-route.json"
        route = _read(route_path)
        scan_profile = route.get("scan_profile")
        scan_profile = scan_profile if isinstance(scan_profile, dict) else {}
        routes.append(
            {
                "id": record.get("id"),
                "category": record.get("category"),
                "selected": route.get("selected"),
                "scan_candidate_pages": scan_profile.get("scan_candidate_pages", []),
                "gold_used": route.get("gold_used"),
            }
        )
    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("fact report has no summary")
    if int(summary.get("expected_pages") or 0) != expected:
        raise ValueError("fact report page count does not match frozen policy")
    if int(summary.get("total_tests") or 0) != int(
        policy.get("expected", {}).get("fact_tests") or 0
    ):
        raise ValueError("fact report test count does not match frozen policy")
    if int(summary.get("missing_page_count") or 0) != 0:
        raise ValueError("fact report contains missing predictions")
    if int(summary.get("invalid_utf8_page_count") or 0) != 0:
        raise ValueError("fact report contains invalid UTF-8 predictions")

    evaluator_artifacts = [
        "operations/tools/evaluate_olmocr_subset.py",
        "pipeline/validation/olmocr_bench.py",
        "pipeline/frameworks/olmocr-bench-evaluator/requirements-lock.txt",
        "pipeline/frameworks/olmocr-bench-evaluator/versions/f7cfe4c/manifest.json",
    ]
    result = {
        "schema_version": "olmocr-holdout-seal-v1",
        "status": "SEALED_FAILED_ACCEPTANCE",
        "sealed_at": datetime.now(UTC).isoformat(),
        "policy_id": policy.get("policy_id"),
        "policy": str(policy_path),
        "policy_sha256": _sha256(policy_path),
        "experiment": str(experiment_path),
        "experiment_sha256": _sha256(experiment_path),
        "report": str(report_path),
        "report_sha256": _sha256(report_path),
        "predictions": predictions,
        "routes": routes,
        "evaluation_attempts": [
            {
                "runtime": ".venv/Scripts/python.exe",
                "status": "FAILED_BEFORE_SCORING",
                "error": "ModuleNotFoundError: fuzzysearch",
                "predictions_regenerated": False,
            },
            {
                "runtime": "pipeline/frameworks/olmocr-bench-evaluator/.venv/Scripts/python.exe",
                "status": "COMPLETED",
                "predictions_regenerated": False,
            },
        ],
        "evaluator_artifacts": [
            {
                "path": relative,
                "sha256": _sha256(PROJECT_ROOT / relative),
            }
            for relative in evaluator_artifacts
        ],
        "summary": summary,
        "acceptance": {
            "fact_score_100_percent": float(summary.get("score") or 0) == 1.0,
            "all_pages_present": int(summary.get("missing_page_count") or 0) == 0,
            "valid_utf8": int(summary.get("invalid_utf8_page_count") or 0) == 0,
            "evaluation_errors_zero": int(summary.get("evaluation_error_count") or 0) == 0,
            "passed": False,
        },
        "next_round_rule": (
            "Do not overwrite or rerun this round. Treat these seven PDFs as diagnostic "
            "data after sealing; freeze a new candidate before opening the still-unused "
            "OmniDocBench 50-page holdout."
        ),
        "claim_boundary": policy.get("claim_boundary"),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Seal an opened olmOCR holdout round.")
    parser.add_argument("policy", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = seal(
        args.policy.resolve(),
        args.experiment.resolve(),
        args.report.resolve(),
        args.output.resolve(),
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "score": result["summary"]["score"],
                "predictions": len(result["predictions"]),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
