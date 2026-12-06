from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_object(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def summarize(
    baseline_validation_path: Path,
    candidate_validation_path: Path,
    experiment_path: Path,
    public_baseline_path: Path,
    public_candidate_path: Path,
) -> dict[str, Any]:
    baseline = _read_object(baseline_validation_path)
    candidate = _read_object(candidate_validation_path)
    experiment = _read_object(experiment_path)
    public_baseline = _read_object(public_baseline_path)
    public_candidate = _read_object(public_candidate_path)

    baseline_source = baseline.get("source", {})
    candidate_source = candidate.get("source", {})
    if baseline_source.get("sha256") != candidate_source.get("sha256"):
        raise ValueError("Baseline and candidate source SHA-256 differ")
    if int(baseline_source.get("page_count") or 0) != 100:
        raise ValueError("The experiment is not the audited 100-page case")

    baseline_metrics = baseline.get("metrics", {})
    candidate_metrics = candidate.get("metrics", {})
    baseline_public_summary = public_baseline.get("summary", {})
    candidate_public_summary = public_candidate.get("summary", {})
    public_keys = (
        "expected_pages",
        "present_pages",
        "missing_page_count",
        "invalid_utf8_page_count",
        "total_tests",
        "passed",
        "failed",
        "evaluation_error_count",
    )
    public_regressions = sum(
        baseline_public_summary.get(key) != candidate_public_summary.get(key)
        for key in public_keys
    )
    selected_repairs = int(experiment.get("selected_count") or 0) + int(
        experiment.get("inline_delimiter_selected_count") or 0
    )

    return {
        "schema_version": "1.0",
        "status": "EXPERIMENTAL_NOT_PROMOTED",
        "updated_at": datetime.now(UTC).isoformat(),
        "gold_used_for_repairs": bool(experiment.get("gold_used")),
        "holdout_used": False,
        "promoted": False,
        "same_source_sha256": True,
        "source": {
            "sha256": str(baseline_source.get("sha256") or ""),
            "pages": int(baseline_source.get("page_count") or 0),
        },
        "baseline": {
            "run": str(experiment.get("source_run") or ""),
            "formulas": int(baseline_metrics.get("formula_count") or 0),
            "formula_structural_failures": int(
                baseline_metrics.get("formula_structural_failures") or 0
            ),
            "katex_failures": int(baseline_metrics.get("katex_failures") or 0),
            "katex_pass_rate": float(
                baseline_metrics.get("katex_pass_rate") or 0
            ),
        },
        "candidate": {
            "run": str(experiment.get("output_run") or ""),
            "formulas": int(candidate_metrics.get("formula_count") or 0),
            "formula_structural_failures": int(
                candidate_metrics.get("formula_structural_failures") or 0
            ),
            "katex_failures": int(candidate_metrics.get("katex_failures") or 0),
            "katex_pass_rate": float(
                candidate_metrics.get("katex_pass_rate") or 0
            ),
            "selected_repairs": selected_repairs,
            "rejected_repairs": int(experiment.get("rejected_count") or 0)
            + int(experiment.get("inline_delimiter_rejected_count") or 0),
            "validation": candidate.get("summary", {}),
        },
        "public_dev": {
            "pages": int(candidate_public_summary.get("present_pages") or 0),
            "passed": int(candidate_public_summary.get("passed") or 0),
            "total": int(candidate_public_summary.get("total_tests") or 0),
            "evaluation_errors": int(
                candidate_public_summary.get("evaluation_error_count") or 0
            ),
            "repair_triggers": 0,
            "summary_regressions": public_regressions,
        },
        "blocking_gaps": [
            "remaining_formula_structure_failures",
            "remaining_katex_failures",
            "no_transcription_gold_for_actual_100_page_case",
            "public_dev_has_zero_repair_triggers",
        ],
        "claim_boundary": (
            "KaTeX renderability and structural checks do not establish semantic "
            "formula correctness; this candidate is not promoted."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-validation", required=True, type=Path)
    parser.add_argument("--candidate-validation", required=True, type=Path)
    parser.add_argument("--experiment", required=True, type=Path)
    parser.add_argument("--public-baseline", required=True, type=Path)
    parser.add_argument("--public-candidate", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = summarize(
        args.baseline_validation,
        args.candidate_validation,
        args.experiment,
        args.public_baseline,
        args.public_candidate,
    )
    _write_object(args.output, report)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
