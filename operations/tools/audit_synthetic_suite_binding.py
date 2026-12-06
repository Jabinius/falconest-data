"""Verify that a synthetic coverage report is bound to the right evidence.

This is a provenance/consistency audit only.  It never evaluates converter
quality and never promotes synthetic pages into public, holdout, or Human Gold
scores.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_counts(left: Any, right: Any) -> bool:
    return isinstance(left, dict) and isinstance(right, dict) and left == right


def audit(
    coverage_report: Path,
    suite_root: Path,
    source_validation_report: Path,
    visual_qa_report: Path,
) -> dict[str, Any]:
    coverage = _read(coverage_report)
    suite = coverage.get("synthetic_challenge_coverage")
    if not isinstance(suite, dict):
        raise ValueError("coverage report has no synthetic_challenge_coverage")
    manifest_path = suite_root / "manifest.json"
    manifest = _read(manifest_path)
    source = _read(source_validation_report)
    visual = _read(visual_qa_report)
    manifest_sha = _sha256(manifest_path)
    suite_id = str(suite.get("suite_id") or "")
    axis_coverage = suite.get("axis_coverage")
    manifest_axis_coverage = manifest.get("axis_coverage")
    summary = suite.get("summary")
    manifest_summary = manifest.get("summary")
    inspected = visual.get("inspected")
    if not isinstance(inspected, list):
        inspected = visual.get("inspected_pages")
    checks: dict[str, bool] = {}
    if isinstance(inspected, list) and inspected and all(
        isinstance(item, dict) for item in inspected
    ):
        check_maps = [
            item.get("checks")
            for item in inspected
            if isinstance(item, dict) and isinstance(item.get("checks"), dict)
        ]
        for name in sorted({str(name) for item in check_maps for name in item}):
            checks[name] = all(bool(item.get(name)) for item in check_maps if name in item)
    elif isinstance(visual.get("checks"), dict):
        checks = {
            str(name): bool(value) for name, value in visual["checks"].items()
        }

    assertions = {
        "suite_id_matches_manifest": suite_id == manifest.get("suite_id"),
        "generator_version_matches": str(suite.get("generator_version"))
        == str(manifest.get("generator_version")),
        "manifest_sha_matches_coverage": suite.get("manifest_sha256") == manifest_sha,
        "source_validation_passed": source.get("passed") is True
        and source.get("status") == "VALIDATED_SOURCE_STRUCTURE",
        "source_validation_sha_matches": source.get("manifest_sha256") == manifest_sha,
        "visual_qa_passed": visual.get("passed") is True
        and visual.get("status") == "VISUAL_QA_PASSED",
        "visual_qa_points_to_suite": visual.get("challenge_root")
        in (str(suite_root.resolve()), str(suite_root)),
        "summary_matches_manifest": _same_counts(summary, manifest_summary),
        "axis_coverage_matches_manifest": _same_counts(axis_coverage, manifest_axis_coverage),
        "inspected_visual_pages_present": bool(inspected),
        "all_aggregated_visual_checks_pass": bool(checks) and all(checks.values()),
        "not_public_or_holdout": suite.get("provenance", {}).get("public_benchmark") is False
        and suite.get("provenance", {}).get("holdout") is False
        and suite.get("public_ranking_eligible") is False,
    }
    return {
        "schema_version": "falconest-synthetic-suite-binding-audit-1.0",
        "status": "PASS_SUITE_EVIDENCE_BOUND"
        if all(assertions.values())
        else "SUITE_EVIDENCE_MISMATCH",
        "created_at": datetime.now(UTC).isoformat(),
        "suite_id": suite_id,
        "generator_version": suite.get("generator_version"),
        "manifest": str(manifest_path),
        "manifest_sha256": manifest_sha,
        "source_validation_report": str(source_validation_report),
        "visual_qa_report": str(visual_qa_report),
        "summary": summary,
        "axis_coverage": axis_coverage,
        "visual_inspected_count": len(inspected) if isinstance(inspected, list) else 0,
        "visual_checks": checks,
        "assertions": assertions,
        "score_eligible": False,
        "claim_boundary": (
            "This report proves only that one synthetic coverage manifest is bound "
            "to its source and visual-QA evidence. It does not prove converter "
            "accuracy, real-world generalization, or a universal 100% result."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("coverage_report", type=Path)
    parser.add_argument("suite_root", type=Path)
    parser.add_argument("source_validation_report", type=Path)
    parser.add_argument("visual_qa_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(
        args.coverage_report.resolve(),
        args.suite_root.resolve(),
        args.source_validation_report.resolve(),
        args.visual_qa_report.resolve(),
    )
    args.output.resolve().write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS_SUITE_EVIDENCE_BOUND" else 2


if __name__ == "__main__":
    raise SystemExit(main())
