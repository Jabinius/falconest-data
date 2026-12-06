from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.util import EVALUATION_ROOT, FRAMEWORKS_ROOT, OPERATIONS_ROOT, PROJECT_ROOT, RUNTIME_DATA_ROOT
from pipeline.capabilities import registry_profiles
from benchmarks.reference_annotations import reference_assessment, reference_path
from benchmarks.research.official_sets import official_omnidocbench_sets
from benchmarks.research.top20 import LOCAL_PIPELINE, PUBLIC_TOOL, rank_candidates

from operations.admin_api import human_gold, real_crossdomain_gold
from operations.admin_api.store import LocalJobStore


RUNS_ROOT = RUNTIME_DATA_ROOT / "runs"
INPUT_ROOT = RUNTIME_DATA_ROOT / "input" / "local" / "admin"
VALIDATION_ROOT = EVALUATION_ROOT / "validation" / "reports"
BENCHMARK_REPORTS = EVALUATION_ROOT / "reports"
BENCHMARK_RUNS = EVALUATION_ROOT / "runs"
BENCHMARK_CANDIDATES = EVALUATION_ROOT / "research" / "candidates.json"
LINEAR_ALGEBRA_REFERENCE = (
    PROJECT_ROOT
    / "benchmarks"
    / "gold-candidates"
    / "linear-algebra-strang-5e-source-ground-truth-v1.json"
)
OMNIDOC_SUBSET = (
    PROJECT_ROOT
    / "benchmarks"
    / "external"
    / "omnidocbench-v1.7"
    / "subset-120.json"
)
OMNIDOC_PDF_INVENTORY = (
    PROJECT_ROOT
    / "benchmarks"
    / "external"
    / "omnidocbench-v1.7"
    / "pdf-inventory.json"
)
OLMOCR_SUBSET = (
    PROJECT_ROOT
    / "benchmarks"
    / "external"
    / "olmocr-bench"
    / "subset-21.json"
)
OLMOCR_DEV_INVENTORY = (
    PROJECT_ROOT
    / "benchmarks"
    / "external"
    / "olmocr-bench"
    / "download-inventory-dev.json"
)
OLMOCR_HOLDOUT_INVENTORY = (
    PROJECT_ROOT
    / "benchmarks"
    / "external"
    / "olmocr-bench"
    / "download-inventory-holdout.json"
)
REGISTRY_PATH = FRAMEWORKS_ROOT / "registry.json"

# Expose a package-like path for the incremental service modules.  The module
# itself remains the compatibility facade so existing imports and monkeypatches
# keep their exact behavior during migration.
__path__ = [str(Path(__file__).with_name("services"))]


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def safe_name(name: str) -> str:
    cleaned = "".join(
        character if character.isalnum() or character in "._- " else "_"
        for character in Path(name).name
    ).strip()
    return cleaned[:180] or "document.pdf"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def omnidoc_official_scorecard(report: dict[str, Any]) -> dict[str, float]:
    summary = (
        report.get("official_summary", {})
        .get("notebook_metric_summary", {})
    )
    metrics = summary.get("metrics", {})

    def metric(name: str, field: str) -> float:
        value = metrics.get(name, {}).get(field)
        return float(value) if isinstance(value, (int, float)) else 0.0

    return {
        "overall": float(summary.get("overall_notebook") or 0),
        "text_accuracy": max(0.0, 1.0 - metric("text_block_Edit_dist", "raw")),
        "formula_cdm": metric("display_formula_CDM", "notebook_value"),
        "table_teds": metric("table_TEDS", "notebook_value"),
        "table_structure_teds": metric(
            "table_TEDS_structure_only", "notebook_value"
        ),
        "reading_order_accuracy": max(
            0.0, 1.0 - metric("reading_order_Edit_dist", "raw")
        ),
    }


def framework_catalog() -> list[dict[str, Any]]:
    registry = read_json(REGISTRY_PATH, {"frameworks": {}})
    profiles = registry_profiles()
    result = []
    for name, entry in registry.get("frameworks", {}).items():
        current = entry.get("current")
        version_entry = entry.get("versions", {}).get(current, {})
        manifest_path = PROJECT_ROOT / version_entry.get("manifest", "")
        manifest = read_json(manifest_path, {})
        runtime = manifest.get("runtime", {})
        runtime_path = PROJECT_ROOT / runtime.get("path", "")
        result.append(
            {
                "name": name,
                "current": current,
                "status": manifest.get("status", "unknown"),
                "offline": bool(manifest.get("offline")),
                "modes": manifest.get("modes", []),
                "default_mode": manifest.get("default_mode"),
                "inputs": manifest.get("inputs", []),
                "outputs": manifest.get("outputs", []),
                "models": manifest.get("models", []),
                "runtime": runtime,
                "hardware": manifest.get("hardware", {}),
                "runtime_exists": runtime_path.exists(),
                "output_protocol_version": "3.0.1",
                "profile_schema_version": "1.0",
                "profiles": [
                    item for item in profiles
                    if item.get("framework") == name
                    and item.get("framework_version") == str(current)
                ],
            }
        )
    return result


def execution_profile_catalog(
    *, input_type: str | None = None,
    worker_rows: list[dict[str, Any]] | None = None,
    enabled_profile_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Project locked local profiles into the website protocol shape.

    Availability is derived from online Worker heartbeats when they are
    supplied.  The registry is still returned when MySQL is unavailable so a
    local-only UI can explain the difference instead of presenting an empty
    selector.
    """

    normalized_input = str(input_type or "").lower().lstrip(".")
    workers = worker_rows or []
    counts: dict[str, int] = {}
    for worker in workers:
        if not worker.get("online"):
            continue
        capabilities = worker.get("capabilities")
        if not isinstance(capabilities, dict):
            continue
        advertised = capabilities.get("profiles")
        if not isinstance(advertised, dict):
            continue
        for profile_id, detail in advertised.items():
            if isinstance(detail, dict) and detail.get("ready") is True:
                counts[str(profile_id)] = counts.get(str(profile_id), 0) + 1

    result: list[dict[str, Any]] = []
    for profile in registry_profiles():
        if normalized_input and normalized_input not in {
            str(item).lower().lstrip(".") for item in profile.get("input_types", [])
        }:
            continue
        item = dict(profile)
        profile_id = str(item["profile_id"])
        worker_count = counts.get(profile_id, 0)
        if workers:
            db_enabled = enabled_profile_ids is None or profile_id in enabled_profile_ids
            item["availability"] = (
                "AVAILABLE" if worker_count and db_enabled else "UNAVAILABLE"
            )
        else:
            item["availability"] = "LOCAL_ONLY"
        item["available_worker_count"] = worker_count
        item["recommended"] = (
            item.get("status") == "stable"
            and item.get("mode") in {"hybrid-high", "standard-accurate", "paddle-vl"}
        )
        # Protocol 3.0.1 has no user-controlled options in the current Worker.
        item["options_schema"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        }
        item["default_options"] = {}
        result.append(item)
    return result


def validation_summary_for(run_dir: Path) -> dict[str, Any] | None:
    candidates = [
        run_dir / "validation" / "report.json",
        *VALIDATION_ROOT.glob(f"{run_dir.name}/**/report.json"),
    ]
    for path in candidates:
        report = read_json(path)
        if report:
            return {
                "path": str(path),
                "summary": report.get("summary", {}),
                "metrics": report.get("metrics", {}),
            }
    return None


def historic_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    if not RUNS_ROOT.exists():
        return runs
    for directory in RUNS_ROOT.iterdir():
        if not directory.is_dir():
            continue
        run = read_json(directory / "run.json")
        if not run:
            continue
        document = read_json(directory / "document.json", {})
        source = Path(str(run.get("source", "")))
        status = run.get("status", "UNKNOWN")
        normalized_status = "SUCCEEDED" if status == "COMPLETED" else status
        artifacts = [
            name
            for name in ("document.json", "document.md", "document.html", "document.docx")
            if (directory / name).exists()
        ]
        if (directory / "validation" / "report.html").exists():
            artifacts.append("validation/report.html")
        runs.append(
            {
                "id": run.get("run_id", directory.name),
                "source": "local-history",
                "file_name": source.name or directory.name,
                "framework": run.get("framework", "unknown"),
                "framework_version": run.get("version"),
                "mode": run.get("mode", "unknown"),
                "status": normalized_status,
                "progress_stage": normalized_status,
                "progress_percent": 100 if normalized_status in {"SUCCEEDED", "NEEDS_REVIEW"} else 0,
                "page_total": document.get("source", {}).get("page_count"),
                "page_done": document.get("source", {}).get("page_count"),
                "elapsed_seconds": run.get("elapsed_seconds"),
                "created_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "run_dir": str(directory),
                "validation": validation_summary_for(directory),
                "artifacts": artifacts,
            }
        )
    return sorted(runs, key=lambda item: item.get("created_at") or "", reverse=True)


def validation_reports() -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    seen: set[str] = set()
    roots = [VALIDATION_ROOT, RUNS_ROOT]
    for root in roots:
        if not root.exists():
            continue
        for path in root.glob("**/report.json"):
            if "validation" not in path.parts and root == RUNS_ROOT:
                continue
            resolved = str(path.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            report = read_json(path)
            if not report:
                continue
            relative = path.relative_to(PROJECT_ROOT)
            reports.append(
                {
                    "id": hashlib.sha1(resolved.encode()).hexdigest()[:12],
                    "path": str(relative).replace("\\", "/"),
                    "run_id": next(
                        (part for part in path.parts if part in {item.name for item in RUNS_ROOT.glob("*")}),
                        path.parent.name,
                    ),
                    "summary": report.get("summary", {}),
                    "metrics": report.get("metrics", {}),
                    "source": report.get("source"),
                    "updated_at": datetime.fromtimestamp(
                        path.stat().st_mtime, UTC
                    ).isoformat(),
                }
            )
    return sorted(reports, key=lambda item: item["updated_at"], reverse=True)


def benchmark_reports() -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    seen: set[str] = set()
    # Build the fallback run lookup once. The former per-run recursive glob
    # rescanned the entire benchmark tree for every row and made the admin
    # endpoint take many seconds (or over a minute on a cold Windows cache).
    benchmark_run_paths: dict[str, Path] = {}
    if BENCHMARK_RUNS.exists():
        for run_path in BENCHMARK_RUNS.glob("**/run.json"):
            benchmark_run_paths.setdefault(run_path.parent.name, run_path)
    for root in (BENCHMARK_RUNS, BENCHMARK_REPORTS):
        if not root.exists():
            continue
        for path in root.glob("**/comparison.json"):
            resolved = str(path.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            report = read_json(path)
            if not isinstance(report, dict):
                continue
            suite_root = (
                path.parent.parent.parent
                if path.parent.parent.name == "reports"
                else None
            )
            runs = []
            for value in report.get("runs", []):
                if not isinstance(value, dict):
                    continue
                run_id = str(value.get("run_id") or "")
                run_metadata: dict[str, Any] = {}
                candidates = []
                if suite_root is not None and run_id:
                    candidates.append(suite_root / run_id / "run.json")
                if run_id:
                    candidates.append(RUNS_ROOT / run_id / "run.json")
                    fallback = benchmark_run_paths.get(run_id)
                    if fallback is not None:
                        candidates.append(fallback)
                for candidate in candidates:
                    loaded = read_json(candidate)
                    if isinstance(loaded, dict):
                        run_metadata = loaded
                        break
                run_value = {
                    **value,
                    "elapsed_seconds": run_metadata.get(
                        "elapsed_seconds",
                        value.get("elapsed_seconds"),
                    ),
                    "started_at": run_metadata.get("started_at"),
                    "finished_at": run_metadata.get("finished_at"),
                }
                legacy_reference = run_value.pop("gold", None)
                legacy_run_reference_path = run_value.pop("gold_path", None)
                if "reference_metrics" not in run_value and legacy_reference is not None:
                    run_value["reference_metrics"] = legacy_reference
                run_value["ground_truth_path"] = (
                    reference_path(value)
                    or legacy_run_reference_path
                    or reference_path(report)
                )
                run_value["reference_available"] = bool(
                    run_value["ground_truth_path"] or run_value.get("reference_metrics")
                )
                run_assessment = reference_assessment({**report, **value})
                run_value["reference_authoritative"] = run_assessment[
                    "authoritative"
                ]
                run_value["reference_exclusion_reason"] = run_assessment[
                    "reason"
                ]
                run_value["formal_comparison_allowed"] = bool(
                    run_assessment["authoritative"]
                )
                runs.append(run_value)
            try:
                relative = path.relative_to(PROJECT_ROOT)
            except ValueError:
                relative = Path("benchmarks") / root.name / path.relative_to(root)
            reports.append(
                {
                    "id": hashlib.sha1(resolved.encode()).hexdigest()[:12],
                    "suite": suite_root.name if suite_root else path.parent.name,
                    "case_id": path.parent.name,
                    "path": str(relative).replace("\\", "/"),
                    "updated_at": datetime.fromtimestamp(
                        path.stat().st_mtime, UTC
                    ).isoformat(),
                    "source_sha256": report.get("source_sha256"),
                    "ground_truth_path": reference_path(report),
                    "reference_available": bool(reference_path(report)),
                    "reference_authoritative": reference_assessment(report)[
                        "authoritative"
                    ],
                    "reference_exclusion_reason": reference_assessment(report)[
                        "reason"
                    ],
                    "formal_comparison_allowed": bool(
                        reference_assessment(report)["authoritative"]
                    ),
                    "caveat": report.get("caveat"),
                    "runs": runs,
                    "comparisons": report.get("comparisons", []),
                }
            )
    return sorted(reports, key=lambda item: item["updated_at"], reverse=True)


def benchmark_research() -> dict[str, Any]:
    registry = read_json(BENCHMARK_CANDIDATES, {})
    if not isinstance(registry, dict):
        registry = {}
    linear_reference = read_json(LINEAR_ALGEBRA_REFERENCE, {})
    linear_reference = (
        linear_reference if isinstance(linear_reference, dict) else {}
    )
    linear_reference_rel = str(
        LINEAR_ALGEBRA_REFERENCE.relative_to(PROJECT_ROOT)
    ).replace("\\", "/")
    linear_assessment = reference_assessment(
        {
            "ground_truth_path": linear_reference_rel,
            "status": linear_reference.get("status"),
            "semantic_gold": linear_reference.get("benchmark", {}).get(
                "semantic_gold"
            )
            if isinstance(linear_reference.get("benchmark"), dict)
            else None,
        }
    )
    linear_reports = sorted(
        str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        for path in BENCHMARK_REPORTS.glob("linear-algebra-strang-5e-*.json")
    ) if BENCHMARK_REPORTS.exists() else []
    linear_algebra_reference = {
        "path": linear_reference_rel,
        "status": linear_reference.get("status"),
        "semantic_gold": linear_reference.get("benchmark", {}).get(
            "semantic_gold"
        )
        if isinstance(linear_reference.get("benchmark"), dict)
        else None,
        "authoritative": linear_assessment["authoritative"],
        "exclusion_reason": linear_assessment["reason"],
        "formal_comparison_allowed": False,
        "usage": "exploratory_source_consistency_only",
        "related_reports": linear_reports,
    }
    exploration_runs: list[dict[str, Any]] = []
    if BENCHMARK_REPORTS.exists():
        for path in BENCHMARK_REPORTS.glob("*exploration*.json"):
            report = read_json(path, {})
            if not isinstance(report, dict):
                continue
            candidate = report.get("candidate")
            candidate = candidate if isinstance(candidate, dict) else {}
            for experiment in report.get("experiments", []):
                if not isinstance(experiment, dict):
                    continue
                exploration_runs.append(
                    {
                        **experiment,
                        "framework": candidate.get("framework"),
                        "version": candidate.get("package_version"),
                        "model": candidate.get("model"),
                        "report": str(path.relative_to(PROJECT_ROOT)).replace(
                            "\\", "/"
                        ),
                        "updated_at": datetime.fromtimestamp(
                            path.stat().st_mtime, UTC
                        ).isoformat(),
                    }
                )
    exploration_runs.sort(
        key=lambda item: str(item.get("updated_at") or ""), reverse=True
    )
    fact_benchmarks: list[dict[str, Any]] = []
    fact_benchmarks_incomplete: list[dict[str, Any]] = []
    if BENCHMARK_REPORTS.exists():
        for path in BENCHMARK_REPORTS.glob("olmocr-*.json"):
            report = read_json(path, {})
            if not isinstance(report, dict):
                continue
            benchmark = report.get("benchmark")
            summary = report.get("summary")
            profile = report.get("conversion_profile")
            evaluator = report.get("evaluator")
            if not isinstance(benchmark, dict) or not isinstance(summary, dict):
                continue
            try:
                report_path = str(path.relative_to(PROJECT_ROOT)).replace(
                    "\\", "/"
                )
            except ValueError:
                report_path = str(path)
            blockers = {
                field: int(summary.get(field, 0) or 0)
                for field in (
                    "missing_page_count",
                    "invalid_utf8_page_count",
                    "evaluation_error_count",
                )
            }
            if any(blockers.values()):
                fact_benchmarks_incomplete.append(
                    {
                        "id": path.stem,
                        "framework": (
                            profile.get("framework")
                            if isinstance(profile, dict)
                            else None
                        ),
                        "version": (
                            profile.get("version")
                            if isinstance(profile, dict)
                            else None
                        ),
                        "mode": (
                            profile.get("mode")
                            if isinstance(profile, dict)
                            else None
                        ),
                        "benchmark": benchmark,
                        "summary": summary,
                        "blockers": blockers,
                        "comparable": False,
                        "claim_boundary": (
                            "This report is retained as failed or incomplete "
                            "evidence. Its score is not included in comparable "
                            "rankings or oracle calculations."
                        ),
                        "report": report_path,
                        "updated_at": datetime.fromtimestamp(
                            path.stat().st_mtime, UTC
                        ).isoformat(),
                    }
                )
                continue
            fact_benchmarks.append(
                {
                    "id": path.stem,
                    "framework": (
                        profile.get("framework")
                        if isinstance(profile, dict)
                        else None
                    ),
                    "version": (
                        profile.get("version")
                        if isinstance(profile, dict)
                        else None
                    ),
                    "mode": (
                        profile.get("mode")
                        if isinstance(profile, dict)
                        else None
                    ),
                    "benchmark": benchmark,
                    "summary": summary,
                    "evaluator": evaluator if isinstance(evaluator, dict) else {},
                    "report": report_path,
                    "updated_at": datetime.fromtimestamp(
                        path.stat().st_mtime, UTC
                    ).isoformat(),
                }
            )
    fact_benchmarks.sort(
        key=lambda item: str(item.get("updated_at") or ""), reverse=True
    )
    fact_benchmarks_incomplete.sort(
        key=lambda item: str(item.get("updated_at") or ""), reverse=True
    )
    fact_comparison: dict[str, Any] = {}
    comparison_path = (
        BENCHMARK_REPORTS / "olmocr-dev-comparison-20260729.json"
    )
    comparison_report = read_json(comparison_path, {})
    if isinstance(comparison_report, dict):
        oracle = comparison_report.get("three_tool_oracle")
        profiles = comparison_report.get("profiles")
        interpretation = comparison_report.get("interpretation")
        if (
            isinstance(oracle, dict)
            and isinstance(profiles, list)
            and isinstance(interpretation, dict)
        ):
            fact_comparison = comparison_report
    richtext_visual_audit: dict[str, Any] = {}
    visual_audit_path = (
        BENCHMARK_REPORTS
        / "olmocr-dev-richtext-facsimile-audit-v1-20260730.json"
    )
    visual_audit_report = read_json(visual_audit_path, {})
    if isinstance(visual_audit_report, dict):
        totals = visual_audit_report.get("totals")
        policy = visual_audit_report.get("policy")
        interpretation = visual_audit_report.get("interpretation")
        if (
            visual_audit_report.get("status") == "COMPLETED"
            and isinstance(totals, dict)
            and isinstance(policy, dict)
            and isinstance(interpretation, dict)
        ):
            try:
                visual_report_path = str(
                    visual_audit_path.relative_to(PROJECT_ROOT)
                ).replace("\\", "/")
            except ValueError:
                visual_report_path = str(visual_audit_path)
            richtext_visual_audit = {
                **visual_audit_report,
                "report": visual_report_path,
                "updated_at": datetime.fromtimestamp(
                    visual_audit_path.stat().st_mtime, UTC
                ).isoformat(),
            }
    source_gold_audit: dict[str, Any] = {}
    source_gold_audit_path = (
        BENCHMARK_REPORTS
        / "olmocr-dev-source-gold-disagreement-audit-20260730.json"
    )
    source_gold_audit_report = read_json(source_gold_audit_path, {})
    if isinstance(source_gold_audit_report, dict):
        official_result = source_gold_audit_report.get("official_result")
        summary = source_gold_audit_report.get("summary")
        items = source_gold_audit_report.get("items")
        if (
            source_gold_audit_report.get("status")
            == "DEVELOPMENT_DIAGNOSTIC"
            and isinstance(official_result, dict)
            and isinstance(summary, dict)
            and isinstance(items, list)
        ):
            try:
                source_gold_report_path = str(
                    source_gold_audit_path.relative_to(PROJECT_ROOT)
                ).replace("\\", "/")
            except ValueError:
                source_gold_report_path = str(source_gold_audit_path)
            source_gold_audit = {
                **source_gold_audit_report,
                "report": source_gold_report_path,
                "updated_at": datetime.fromtimestamp(
                    source_gold_audit_path.stat().st_mtime, UTC
                ).isoformat(),
            }
    sample_coverage_gap: dict[str, Any] = {}
    sample_gap_path = (
        BENCHMARK_REPORTS / "pdf-evaluation-coverage-v2-20260804.json"
    )
    sample_gap_report = read_json(sample_gap_path, {})
    if isinstance(sample_gap_report, dict):
        axes = sample_gap_report.get("axes")
        summary = sample_gap_report.get("summary")
        if isinstance(axes, list) and isinstance(summary, dict):
            try:
                sample_report_path = str(
                    sample_gap_path.relative_to(PROJECT_ROOT)
                ).replace("\\", "/")
            except ValueError:
                sample_report_path = str(sample_gap_path)
            sample_coverage_gap = {
                **sample_gap_report,
                "report": sample_report_path,
                "updated_at": datetime.fromtimestamp(
                    sample_gap_path.stat().st_mtime, UTC
                ).isoformat(),
            }
    synthetic_challenge_suite: dict[str, Any] = {}
    synthetic_coverage = sample_coverage_gap.get(
        "synthetic_challenge_coverage"
    )
    if isinstance(synthetic_coverage, dict):
        # Bind validation artifacts to the suite actually reported by the
        # coverage manifest.  Hard-coding v1.1 here previously made the UI
        # label v1.2 while exposing an older manifest hash and QA report.
        suite_id = str(
            synthetic_coverage.get("suite_id") or "pdf-richtext-adversarial-v1.2"
        )
        predecessor_suite_id = suite_id.rsplit(".", 1)[0]
        visual_path = (
            BENCHMARK_REPORTS
            / f"{suite_id}-visual-qa-20260731.json"
        )
        source_validation_path = (
            BENCHMARK_REPORTS
            / f"{suite_id}-source-validation-20260731.json"
        )
        predecessor_path = (
            BENCHMARK_REPORTS
            / f"{predecessor_suite_id}-visual-qa-20260731.json"
        )
        visual_report = read_json(visual_path, {})
        source_validation_report = read_json(source_validation_path, {})
        predecessor_report = read_json(predecessor_path, {})
        binding_path = (
            BENCHMARK_REPORTS
            / f"{suite_id}-suite-binding-audit-20260806.json"
        )
        binding_report = read_json(binding_path, {})

        def relative_report(path: Path) -> str:
            try:
                return str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
            except ValueError:
                return str(path)

        latest_candidate_report: dict[str, Any] = {}
        latest_candidate_path: Path | None = None
        candidate_names = (
            f"{suite_id}-opendataloader-2.5.0-local-fast-normalizer-numeric-script-v8-fact-v11-20260801.json",
            f"{suite_id}-opendataloader-2.5.0-local-fast-normalizer-conservative-style-v7-fact-v10-20260801.json",
        )
        for candidate_name in candidate_names:
            candidate_path = BENCHMARK_REPORTS / candidate_name
            if candidate_path.is_file():
                latest_candidate_path = candidate_path
                latest_candidate_report = read_json(candidate_path, {})
                break
        latest_candidate: dict[str, Any] = {}
        if isinstance(latest_candidate_report, dict):
            candidate_benchmark = latest_candidate_report.get("benchmark")
            candidate_conversion = latest_candidate_report.get("conversion_profile")
            candidate_representations = latest_candidate_report.get("representations")
            candidate_normalized = (
                candidate_representations.get("normalized", {})
                if isinstance(candidate_representations, dict)
                else {}
            )
            candidate_raw = (
                candidate_representations.get("raw", {})
                if isinstance(candidate_representations, dict)
                else {}
            )
            normalized_total = (
                candidate_normalized.get("summary", {}).get("total", {})
                if isinstance(candidate_normalized, dict)
                else {}
            )
            raw_total = (
                candidate_raw.get("summary", {}).get("total", {})
                if isinstance(candidate_raw, dict)
                else {}
            )
            if isinstance(candidate_benchmark, dict) and isinstance(
                candidate_conversion, dict
            ):
                latest_candidate = {
                    "suite_id": candidate_benchmark.get("suite_id"),
                    "framework": candidate_conversion.get("framework"),
                    "version": candidate_conversion.get("version"),
                    "mode": candidate_conversion.get("mode"),
                    "raw_passed": int(raw_total.get("passed") or 0),
                    "raw_total": int(raw_total.get("total") or 0),
                    "normalized_passed": int(normalized_total.get("passed") or 0),
                    "normalized_total": int(normalized_total.get("total") or 0),
                    "normalized_fact_check_rate": normalized_total.get(
                        "fact_check_rate"
                    ),
                    "conversion_status": candidate_conversion.get("status"),
                    "conversion_elapsed_seconds": candidate_conversion.get(
                        "elapsed_seconds"
                    ),
                    "report": (
                        relative_report(latest_candidate_path)
                        if latest_candidate_path is not None
                        else None
                    ),
                    "score_eligible": False,
                    "measurement_kind": "synthetic_development_fact_only",
                    "claim_boundary": (
                        "This is one deterministic synthetic candidate after local "
                        "normalization. It is not a public ranking, Human Gold, "
                        "holdout result, or universal 100% claim."
                    ),
                }

        visual_inspected_pages = (
            visual_report.get("inspected_pages", [])
            if isinstance(visual_report, dict)
            else []
        )
        visual_checks = (
            visual_report.get("checks", {})
            if isinstance(visual_report, dict)
            else {}
        )
        # v1.2 stores per-page QA records under `inspected`, whereas v1.1
        # used the already-aggregated `inspected_pages`/`checks` shape.
        if not isinstance(visual_inspected_pages, list) or not visual_inspected_pages:
            inspected_records = (
                visual_report.get("inspected", [])
                if isinstance(visual_report, dict)
                else []
            )
            if isinstance(inspected_records, list):
                visual_inspected_pages = [
                    f"{item.get('document')}#page={item.get('page')}"
                    for item in inspected_records
                    if isinstance(item, dict)
                    and item.get("document")
                    and item.get("page") is not None
                ]
                per_page_checks = [
                    item.get("checks")
                    for item in inspected_records
                    if isinstance(item, dict)
                    and isinstance(item.get("checks"), dict)
                ]
                if per_page_checks:
                    check_names = sorted(
                        {
                            str(name)
                            for checks in per_page_checks
                            for name in checks
                        }
                    )
                    visual_checks = {
                        name: all(
                            bool(checks.get(name))
                            for checks in per_page_checks
                            if name in checks
                        )
                        for name in check_names
                    }

        synthetic_challenge_suite = {
            **synthetic_coverage,
            "latest_candidate": latest_candidate,
            "evidence_binding": {
                "status": str(binding_report.get("status") or "NOT_RUN"),
                "assertions_passed": int(
                    sum(
                        bool(value)
                        for value in (binding_report.get("assertions") or {}).values()
                    )
                )
                if isinstance(binding_report.get("assertions"), dict)
                else 0,
                "assertions_total": int(
                    len(binding_report.get("assertions") or {})
                )
                if isinstance(binding_report.get("assertions"), dict)
                else 0,
                "report": (
                    relative_report(binding_path)
                    if binding_path.is_file()
                    else None
                ),
                "score_eligible": bool(binding_report.get("score_eligible")),
            },
            "source_validation": {
                **(
                    synthetic_coverage.get("source_validation")
                    if isinstance(
                        synthetic_coverage.get("source_validation"), dict
                    )
                    else {}
                ),
                "report": (
                    relative_report(source_validation_path)
                    if source_validation_path.is_file()
                    else None
                ),
                "manifest_sha256": (
                    source_validation_report.get("manifest_sha256")
                    if isinstance(source_validation_report, dict)
                    else None
                ),
            },
            "visual_qa": {
                **(
                    synthetic_coverage.get("visual_qa")
                    if isinstance(synthetic_coverage.get("visual_qa"), dict)
                    else {}
                ),
                "report": (
                    relative_report(visual_path)
                    if visual_path.is_file()
                    else None
                ),
                "inspected_pages": (
                    visual_inspected_pages
                ),
                "checks": (
                    visual_checks
                ),
                "formula_layout_observed": (
                    visual_report.get("formula_layout_observed", [])
                    if isinstance(visual_report, dict)
                    else []
                ),
            },
            "failed_predecessor": (
                {
                    "suite_id": predecessor_report.get("suite_id"),
                    "status": predecessor_report.get("status"),
                    "defect_count": len(
                        predecessor_report.get("defects", [])
                    ),
                    "ranking_eligible": predecessor_report.get(
                        "ranking_eligible"
                    ),
                    "report": relative_report(predecessor_path),
                }
                if isinstance(predecessor_report, dict)
                and predecessor_report.get("status") == "VISUAL_QA_FAILED"
                else None
            ),
            "updated_at": datetime.fromtimestamp(
                max(
                    path.stat().st_mtime
                    for path in (
                        sample_gap_path,
                        visual_path,
                        source_validation_path,
                        binding_path,
                    )
                    if path.is_file()
                ),
                UTC,
            ).isoformat(),
        }
    synthetic_tool_comparison: dict[str, Any] = {}
    synthetic_tool_comparison_path = (
        BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.1-tool-comparison-v2-20260731.json"
    )
    synthetic_tool_comparison_report = read_json(
        synthetic_tool_comparison_path, {}
    )
    if isinstance(synthetic_tool_comparison_report, dict):
        profiles = synthetic_tool_comparison_report.get("profiles")
        capability_matrix = synthetic_tool_comparison_report.get(
            "capability_matrix"
        )
        benchmark = synthetic_tool_comparison_report.get("benchmark")
        if (
            synthetic_tool_comparison_report.get("status") == "COMPLETED"
            and isinstance(profiles, list)
            and isinstance(capability_matrix, list)
            and isinstance(benchmark, dict)
            and benchmark.get("same_source_and_gold_for_all_tools") is True
        ):
            try:
                comparison_report_path = str(
                    synthetic_tool_comparison_path.relative_to(PROJECT_ROOT)
                ).replace("\\", "/")
            except ValueError:
                comparison_report_path = str(synthetic_tool_comparison_path)
            synthetic_tool_comparison = {
                **synthetic_tool_comparison_report,
                "report": comparison_report_path,
                "updated_at": datetime.fromtimestamp(
                    synthetic_tool_comparison_path.stat().st_mtime, UTC
                ).isoformat(),
            }
    pdf_richtext_solution: dict[str, Any] = {}
    solution_paths = {
        "semantic": BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.2-opendataloader-2.5.0-local-fast-normalizer-numeric-script-v8-fact-v11-20260801.json",
        "performance": BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.2-opendataloader-2.5.0-local-fast-performance-400-20260731.json",
        "source": BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.2-source-validation-20260731.json",
        "visual": BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.2-visual-qa-20260731.json",
        "geometry": BENCHMARK_REPORTS
        / "pdf-richtext-adversarial-v1.2-underline-source-geometry-v2-20260731.json",
        "public_dev": BENCHMARK_REPORTS
        / "olmocr-dev-opendataloader-2.5.0-local-fast-normalizer-numeric-script-v8-20260801.json",
        "public_baseline": BENCHMARK_REPORTS
        / "olmocr-dev-opendataloader-2.5.0-local-fast-20260729.json",
        "time_frontier": BENCHMARK_REPORTS
        / "pdf-richtext-time-budget-frontier-20260803.json",
        "formula_repair": BENCHMARK_REPORTS
        / "paddle-vllm-045-100p-formula-env-inline-repair-v3-20260803.json",
        "formula_orphan_parenthesis": BENCHMARK_REPORTS
        / "paddle-vllm-045-100p-formula-orphan-parenthesis-v7-20260807.json",
        "formula_residual_candidates": BENCHMARK_REPORTS
        / "paddle-100p-formula-residual-glm-ocr-candidates-20260804.json",
        "formula_residual_audit": BENCHMARK_REPORTS
        / "paddle-100p-formula-residual-glm-ocr-qualitative-audit-20260804.json",
        "docling_public_gap_preflight": BENCHMARK_REPORTS
        / "pdf-public-sample-gap-docling-cpu-preflight-20260807.json",
        "docling_adapter_cpu_smoke": BENCHMARK_REPORTS
        / "pdf-public-sample-gap-docling-adapter-cpu-smoke-20260807.json",
        "docling_2115_cpu_smoke": BENCHMARK_REPORTS
        / "pdf-public-sample-gap-docling-2115-cpu-smoke-20260807.json",
        "picture_semantics": BENCHMARK_REPORTS
        / "florence-2-picture-semantics-fixed5-20260803.json",
        "picture_semantics_cpu": BENCHMARK_REPORTS
        / "florence-2-picture-semantics-cpu-fixed5-20260807.json",
        "picture_semantics_cpu_fixed20": BENCHMARK_REPORTS
        / "florence-2-picture-semantics-cpu-fixed20-20260807.json",
        "picture_semantics_audit": BENCHMARK_REPORTS
        / "florence-2-picture-semantics-fixed5-qualitative-audit-20260803.json",
        "glm_picture_text": BENCHMARK_REPORTS
        / "glm-ocr-picture-regions-text-fixed5-20260803.json",
        "glm_picture_text_audit": BENCHMARK_REPORTS
        / "glm-ocr-picture-regions-text-fixed5-qualitative-audit-20260803.json",
        "paddle_picture_regions": BENCHMARK_REPORTS
        / "paddleocr-vl-picture-regions-fixed5-20260803.json",
        "paddle_picture_regions_audit": BENCHMARK_REPORTS
        / "paddleocr-vl-picture-regions-fixed5-qualitative-audit-20260803.json",
        "infinity_picture_regions": BENCHMARK_REPORTS
        / "infinity-parser2-flash-picture-regions-fixed5-20260804.json",
        "infinity_picture_regions_audit": BENCHMARK_REPORTS
        / "infinity-parser2-flash-picture-regions-fixed5-qualitative-audit-20260804.json",
        "picture_candidate_bundle": BENCHMARK_REPORTS
        / "picture-region-four-provider-candidate-bundle-fixed5-20260804.json",
        "picture_candidate_bundle_v2": BENCHMARK_REPORTS
        / "picture-region-candidate-bundle-fixed20-v2-20260805.json",
    }
    solution_reports = {
        name: read_json(path, {}) for name, path in solution_paths.items()
    }
    segmented_copy_browser = read_json(
        BENCHMARK_REPORTS
        / "segmented-copy-real-browser-resilient-v17-copy-complete-v1-windows-v2-20260805.json",
        {},
    )
    segmented_copy_linux = read_json(
        BENCHMARK_REPORTS
        / "segmented-copy-real-browser-resilient-v17-copy-complete-v1-linux-three-engine-v2-20260805.json",
        {},
    )
    formula_boundary_repair = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-045-100p-formula-boundary-repair-v4-20260804.json",
        {},
    )
    formula_three_provider_audit = read_json(
        BENCHMARK_REPORTS
        / "paddle-100p-formula-residual-three-provider-mfr-audit-20260804.json",
        {},
    )
    formula_visual_fallback_browser = read_json(
        BENCHMARK_REPORTS
        / "segmented-copy-formula-visual-fallback-v5b-windows-20260804.json",
        {},
    )
    acceptance_contract = read_json(
        PROJECT_ROOT
        / "benchmarks"
        / "policies"
        / "pdf-richtext-acceptance-contract-v1.json",
        {},
    )
    confidence_routed_candidate = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-045-100p-confidence-routed-v6-20260804.json",
        {},
    )
    local_pdf_inventory = read_json(
        BENCHMARK_REPORTS / "local-pdf-corpus-inventory-20260804.json",
        {},
    )
    pdfjs_structure_pack = read_json(
        BENCHMARK_REPORTS / "pdfjs-structure-pack-v1-20260804.json",
        {},
    )
    pdf_object_structure = read_json(
        BENCHMARK_REPORTS / "pdf-object-structure-pack-baseline-20260804.json",
        {},
    )
    native_object_fallback = read_json(
        BENCHMARK_REPORTS / "pdfjs-native-object-fallback-v1-20260804.json",
        {},
    )
    native_object_100p = read_json(
        BENCHMARK_REPORTS / "native-pdf-object-100p-dual-layer-v3-20260804.json",
        {},
    )
    structure_conversion_matrix = read_json(
        BENCHMARK_REPORTS / "pdfjs-structure-conversion-matrix-v2-20260804.json",
        {},
    )
    resilient_local_pdf = read_json(
        BENCHMARK_REPORTS / "resilient-local-pdf-v1.2-20260804.json",
        {},
    )
    resilient_selected8_composite = read_json(
        BENCHMARK_REPORTS
        / "resilient-selected8-composite-resource-profile-20260806.json",
        {},
    )
    resilient_selected8_composite_vllm_fixed = read_json(
        BENCHMARK_REPORTS
        / "resilient-selected8-composite-vllm-fixed-resource-profile-20260806.json",
        {},
    )
    resilient_selected8_formula_alignment = read_json(
        BENCHMARK_REPORTS
        / "resilient-selected8-composite-vllm-fixed-formula-alignment-20260806.json",
        {},
    )
    post_holdout_vllm_diagnostic = read_json(
        BENCHMARK_REPORTS
        / "omnidocbench-holdout50-vllm-fixed-diagnostic-20260806.json",
        {},
    )
    paddle_cpu_layout_selected8 = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-selected8-diagnostic-20260806.json",
        {},
    )
    paddle_cpu_layout_holdout50 = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-holdout50-table-repair-20260806.json",
        {},
    )
    xfund_scan_matrix = read_json(
        BENCHMARK_REPORTS
        / "xfund-v1.0-multilingual-forms-method-matrix-v2-20260804.json",
        {},
    )
    xfund_scan_results = {
        str(item.get("run_id") or ""): item
        for item in xfund_scan_matrix.get("results", [])
        if isinstance(item, dict)
    }
    mixed_scan_matrix = read_json(
        BENCHMARK_REPORTS / "mixed-native-scan-method-matrix-v2-20260804.json",
        {},
    )
    mixed_scan_results = {
        str(item.get("run_id") or ""): item
        for item in mixed_scan_matrix.get("results", [])
        if isinstance(item, dict)
    }
    ocr_candidate_comparison = read_json(
        BENCHMARK_REPORTS / "xfund-dev20-paddle-glm-ocr-candidates-v1-20260804.json",
        {},
    )
    ocr_line_fusion = read_json(
        BENCHMARK_REPORTS
        / "xfund-dev20-gold-free-paddle-glm-line-fusion-v1-20260804.json",
        {},
    )
    ocr_error_analysis = read_json(
        BENCHMARK_REPORTS
        / "mixed-native-scan-v1.4-text-error-analysis-20260804.json",
        {},
    )
    budgeted_ocr_evaluation = read_json(
        BENCHMARK_REPORTS
        / "xfund-dev20-integrated-budgeted-ocr-specialist-v1-20260804.json",
        {},
    )
    budgeted_ocr_baseline = read_json(
        BENCHMARK_REPORTS
        / "xfund-dev20-integrated-budgeted-ocr-paddle-baseline-v1-20260804.json",
        {},
    )
    budgeted_ocr_experiment = read_json(
        BENCHMARK_RUNS
        / "xfund-v1.0-multilingual-forms-dev20-20260804"
        / "integrated-budgeted-ocr-specialist-v1"
        / "experiment.json",
        {},
    )
    budgeted_ocr_richtext = read_json(
        BENCHMARK_RUNS
        / "xfund-v1.0-multilingual-forms-dev20-20260804"
        / "budgeted-ocr-richtext-candidate-v1-final"
        / "richtext-audit.json",
        {},
    )
    budgeted_ocr_copy = read_json(
        BENCHMARK_REPORTS
        / "xfund-dev20-budgeted-ocr-richtext-segmented-copy-windows-async-v2-20260804.json",
        {},
    )
    olmocr_holdout_round1 = read_json(
        BENCHMARK_REPORTS
        / "olmocr-holdout-round1-resilient-v1.4-page-fusion-20260804.json",
        {},
    )
    olmocr_holdout_round1_seal = read_json(
        PROJECT_ROOT
        / "benchmarks"
        / "audits"
        / "olmocr-holdout-round1-resilient-v1.4-page-fusion-seal-20260804.json",
        {},
    )
    olmocr_holdout_round1_experiment = read_json(
        BENCHMARK_RUNS
        / "olmocr-holdout-round1-20260804"
        / "resilient-local-pdf-semantic-first-page-fusion"
        / "experiment.json",
        {},
    )
    olmocr_holdout_round1_risk = read_json(
        BENCHMARK_REPORTS
        / "olmocr-opened-round1-region-risk-raster-v0-20260804.json",
        {},
    )
    olmocr_risk_routing_diagnostic = read_json(
        BENCHMARK_REPORTS
        / "olmocr-opened-round1-risk-routing-diagnostic-v1-20260804.json",
        {},
    )
    dense_tiny_glm_budget = read_json(
        BENCHMARK_REPORTS / "dense-tiny-glm450-budget-v1-20260804.json",
        {},
    )
    resilient_v15_actual100 = read_json(
        BENCHMARK_REPORTS
        / "resilient-v1.5-actual100-formula-textbook-20260804.json",
        {},
    )
    resilient_v16_actual100_resource = read_json(
        BENCHMARK_REPORTS
        / "resilient-v16-docling-primary-actual100-resource-profile-20260805.json",
        {},
    )
    resilient_v16_formula_residual = read_json(
        BENCHMARK_REPORTS
        / "resilient-v16-docling-primary-formula-residual-summary-20260805.json",
        {},
    )
    resilient_v17_adaptive_mixed20 = read_json(
        BENCHMARK_REPORTS / "resilient-v17-adaptive-mixed20-summary-20260805.json",
        {},
    )
    resilient_v17_adaptive_actual100 = read_json(
        BENCHMARK_REPORTS / "resilient-v17-adaptive-actual100-summary-20260805.json",
        {},
    )
    resilient_v17_formula_residuals = read_json(
        BENCHMARK_REPORTS
        / "resilient-v17-adaptive-actual100-formula-residual-summary-20260805.json",
        {},
    )
    xfund_holdout_round1 = read_json(
        PROJECT_ROOT
        / "benchmarks"
        / "holdout"
        / "xfund-round1-20260805"
        / "official-score"
        / "resilient-v17-round-result.json",
        {},
    )
    xfund_holdout_round2 = read_json(
        PROJECT_ROOT
        / "benchmarks"
        / "holdout"
        / "xfund-round2-20260805"
        / "official-score"
        / "matrix-round-result.json",
        {},
    )
    resilient_v16_gpu_values = resilient_v16_actual100_resource.get("gpu", [])
    resilient_v16_gpu = (
        resilient_v16_gpu_values[0]
        if isinstance(resilient_v16_gpu_values, list)
        and resilient_v16_gpu_values
        and isinstance(resilient_v16_gpu_values[0], dict)
        else resilient_v16_gpu_values
        if isinstance(resilient_v16_gpu_values, dict)
        else {}
    )
    region_residual_diagnostic = read_json(
        BENCHMARK_REPORTS
        / "resilient-region-residual-diagnostic-v1-20260804.json",
        {},
    )
    composite_multidomain_profile = read_json(
        BENCHMARK_REPORTS
        / "composite-multidomain-dev100-v15-resource-profile-rerun2-20260804.json",
        {},
    )
    composite_multidomain_validation = read_json(
        BENCHMARK_RUNS
        / "composite-multidomain-dev100-v15-20260804"
        / "composite-multidomain-dev100-risk-page-fusion-rerun2-unicode-audit"
        / "validation"
        / "report.json",
        {},
    )
    composite_multidomain_residual = read_json(
        PROJECT_ROOT
        / "benchmarks"
        / "diagnostics"
        / "composite-multidomain-dev100-residual-regions-v13-stable-id-20260804"
        / "residual-region-plan.json",
        {},
    )
    composite_formula_candidates = read_json(
        BENCHMARK_REPORTS
        / "composite-multidomain-dev100-formula-candidate-comparison-v5-deterministic-first-20260804.json",
        {},
    )
    composite_deterministic_repairs = read_json(
        BENCHMARK_REPORTS
        / "composite-multidomain-dev100-deterministic-formula-repairs-v2-stable-id-20260804.json",
        {},
    )
    composite_formula_consensus = read_json(
        BENCHMARK_REPORTS
        / "composite-multidomain-dev100-formula-multi-expert-consensus-v2-interval-aware-20260804.json",
        {},
    )
    platform_compatibility = read_json(
        BENCHMARK_REPORTS / "platform-compatibility-matrix-v3-20260805.json",
        {},
    )
    omnidoc_holdout_root = (
        PROJECT_ROOT
        / "benchmarks"
        / "holdout"
        / "omnidocbench-round1-20260805"
    )
    omnidoc_holdout_freeze = read_json(
        omnidoc_holdout_root / "strategy-freeze.json", {}
    )
    omnidoc_holdout_predictions = read_json(
        omnidoc_holdout_root
        / "prediction-artifacts"
        / "prediction-seal.json",
        {},
    )
    omnidoc_holdout_result = read_json(
        omnidoc_holdout_root / "official-score" / "round-result.json", {}
    )
    mineru_image_protocol_guard = read_json(
        BENCHMARK_REPORTS
        / "mineru-image-overflow-protocol-guard-v1-20260805.json",
        {},
    )
    mineru_image_protocol_replay = read_json(
        BENCHMARK_REPORTS
        / "mineru-image-overflow-protocol-replay-dev70-v1-20260805.json",
        {},
    )
    omnidoc_holdout_runs = {
        str(item.get("id") or ""): item
        for item in omnidoc_holdout_predictions.get("methods", [])
        if isinstance(item, dict)
    }
    omnidoc_holdout_methods = []
    for item in omnidoc_holdout_result.get("methods", []):
        if not isinstance(item, dict):
            continue
        method_id = str(item.get("id") or "")
        report = read_json(Path(str(item.get("report") or "")), {})
        runtime = omnidoc_holdout_runs.get(method_id, {})
        omnidoc_holdout_methods.append(
            {
                "id": method_id,
                "status": str(item.get("status") or "NOT_RUN"),
                "exit_code": int(runtime.get("exit_code") or 0),
                "timed_out": bool(runtime.get("timed_out")),
                "seconds": float(runtime.get("wall_seconds") or 0),
                "within_1800_seconds": bool(
                    runtime.get("within_1800_seconds")
                ),
                "predictions": int(runtime.get("prediction_count") or 0),
                "empty_predictions": int(
                    runtime.get("empty_predictions") or 0
                ),
                "inventory_present": int(
                    report.get("prediction_inventory", {}).get(
                        "present_count"
                    )
                    or 0
                ),
                "inventory_expected": int(
                    report.get("prediction_inventory", {}).get(
                        "expected_count"
                    )
                    or 0
                ),
                **omnidoc_official_scorecard(report),
            }
        )
    composite_consensus_summary = composite_formula_consensus.get("summary", {})
    composite_consensus_experts = composite_consensus_summary.get("experts", {})
    composite_gpu_entries = composite_multidomain_profile.get("gpu", [])
    composite_gpu = (
        next(
            (item for item in composite_gpu_entries if isinstance(item, dict)),
            {},
        )
        if isinstance(composite_gpu_entries, list)
        else composite_gpu_entries
        if isinstance(composite_gpu_entries, dict)
        else {}
    )
    semantic_summary = (
        solution_reports["semantic"]
        .get("representations", {})
        .get("normalized", {})
        .get("summary", {})
        .get("total", {})
    )
    performance_summary = solution_reports["performance"].get("summary", {})
    performance_time = solution_reports["performance"].get("time_budget", {})
    public_summary = solution_reports["public_dev"].get("summary", {})
    public_baseline_summary = solution_reports["public_baseline"].get("summary", {})
    time_frontier = solution_reports["time_frontier"]
    accuracy_leader = time_frontier.get("best_observed_accuracy", {})
    budget_leader = time_frontier.get(
        "best_observed_budget_compliant_single_profile",
        {},
    )
    actual_100_page = time_frontier.get("actual_100_page_throughput", {})
    actual_100_metrics = actual_100_page.get("metrics", {})
    actual_100_summary = actual_100_page.get("validation_summary", {})
    formula_repair = solution_reports["formula_repair"]
    formula_orphan_parenthesis = solution_reports["formula_orphan_parenthesis"]
    formula_residual_candidates = solution_reports["formula_residual_candidates"]
    formula_residual_audit = solution_reports["formula_residual_audit"]
    docling_public_gap_preflight = solution_reports[
        "docling_public_gap_preflight"
    ]
    docling_adapter_cpu_smoke = solution_reports[
        "docling_adapter_cpu_smoke"
    ]
    docling_2115_cpu_smoke = solution_reports["docling_2115_cpu_smoke"]
    docling_attempts = docling_public_gap_preflight.get(
        "full_23_page_attempts", {}
    )
    docling_full_candidate = (
        docling_attempts.get("table_enabled")
        or docling_attempts.get("no_tables")
        or {}
    )
    docling_table_enabled = docling_attempts.get("table_enabled") or {}
    docling_no_tables = docling_attempts.get("no_tables") or {}
    picture_semantics = solution_reports["picture_semantics"]
    picture_semantics_cpu = solution_reports["picture_semantics_cpu"]
    picture_semantics_cpu_fixed20 = solution_reports[
        "picture_semantics_cpu_fixed20"
    ]
    picture_semantics_audit = solution_reports["picture_semantics_audit"]
    glm_picture_text = solution_reports["glm_picture_text"]
    glm_picture_text_audit = solution_reports["glm_picture_text_audit"]
    paddle_picture_regions = solution_reports["paddle_picture_regions"]
    paddle_picture_regions_audit = solution_reports[
        "paddle_picture_regions_audit"
    ]
    infinity_picture_regions = solution_reports["infinity_picture_regions"]
    infinity_picture_regions_audit = solution_reports[
        "infinity_picture_regions_audit"
    ]
    picture_candidate_bundle = solution_reports["picture_candidate_bundle"]
    picture_candidate_bundle_v2 = solution_reports["picture_candidate_bundle_v2"]
    formula_inline_probe = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-holdout50-inline-underline-repair-probe-20260806.json",
        {},
    )
    nearby_caption_probe = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-holdout50-nearby-image-caption-probe-v2-20260806.json",
        {},
    )
    image_crop_probe = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-holdout50-image-crop-fallback-probe-20260806.json",
        {},
    )
    region_gold_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "region-gold-candidates-15-20260803.json"
    )
    region_gold_review_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "region-gold-review.html"
    )
    region_gold = read_json(region_gold_path, {})
    resilient_v12_review_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "resilient-v1.2-human-review-20260804"
        / "manifest.json"
    )
    resilient_v12_review = read_json(resilient_v12_review_path, {})
    composite_formula_blind_review_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "composite-dev100-formula-blind-review-v1-20260804"
        / "manifest.json"
    )
    composite_formula_blind_review = read_json(
        composite_formula_blind_review_path, {}
    )
    image_semantics_gold_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "image-semantics-candidates-20-20260804.json"
    )
    image_semantics_gold = read_json(image_semantics_gold_path, {})
    human_gold_readiness_path = (
        BENCHMARK_REPORTS / "human-gold-readiness-v1-20260805.json"
    )
    human_gold_readiness = read_json(human_gold_readiness_path, {})
    human_gold_review_center = read_json(
        BENCHMARK_REPORTS / "human-gold-review-center-v1-20260806.json", {}
    )
    human_gold_submission_status = human_gold.submission_status()
    human_gold_writeback = read_json(
        BENCHMARK_REPORTS / "human-gold-writeback-readiness-v1-20260806.json", {}
    )
    real_crossdomain_path = (
        PROJECT_ROOT
        / "benchmarks"
        / "gold-candidates"
        / "real-crossdomain-human-gold-v1-20260806"
        / "manifest.json"
    )
    real_crossdomain_human_gold = read_json(real_crossdomain_path, {})
    real_crossdomain_submission_status = real_crossdomain_gold.status()
    real_crossdomain_queue_audit_path = (
        BENCHMARK_REPORTS / "real-crossdomain-human-gold-queue-audit-20260806.json"
    )
    real_crossdomain_queue_audit = read_json(real_crossdomain_queue_audit_path, {})
    real_crossdomain_manifest_sha = (
        sha256_file(real_crossdomain_path)
        if real_crossdomain_path.is_file()
        else ""
    )
    degradation_manifest = read_json(
        PROJECT_ROOT
        / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json",
        {},
    )
    selected8_runtime_gate_report_path = (
        BENCHMARK_REPORTS
        / "budgeted-structure-selected8-runtime-gate-20260806-rerun.json"
    )
    if not selected8_runtime_gate_report_path.is_file():
        selected8_runtime_gate_report_path = (
            BENCHMARK_REPORTS
            / "budgeted-structure-selected8-runtime-gate-20260806.json"
        )
    selected8_runtime_gate = read_json(selected8_runtime_gate_report_path, {})
    selected8_runtime_gate_report = (
        "benchmarks/reports/" + selected8_runtime_gate_report_path.name
    )
    consensus_safe_fusion_path = (
        PROJECT_ROOT
        / "benchmarks/runs/olmocr-dev-20260806/infinity-consensus-safe-4way-v4/experiment.json"
    )
    consensus_safe_fusion = read_json(consensus_safe_fusion_path, {})
    docx_readiness_path = (
        BENCHMARK_REPORTS / "docx-export-readiness-20260806.json"
    )
    docx_readiness = read_json(docx_readiness_path, {})
    richtext_export_audit = read_json(
        BENCHMARK_REPORTS
        / "paddle-vllm-cpu-layout-holdout50-richtext-export-audit-20260806.json",
        {},
    )
    docx_visual = docx_readiness.get("visual_render")
    if not isinstance(docx_visual, dict):
        docx_visual = {}
    docx_wps_visual_pass = bool(
        docx_visual.get("wps_conversion_started")
        and docx_visual.get("wps_visual_inspection") == "PASS"
    )
    completion_audit_path = (
        BENCHMARK_REPORTS / "pdf-richtext-completion-audit-20260806.json"
    )
    completion_audit = read_json(completion_audit_path, {})
    evaluation_readiness_path = (
        BENCHMARK_REPORTS / "pdf-richtext-evaluation-readiness-20260807.json"
    )
    evaluation_readiness = read_json(evaluation_readiness_path, {})
    degradation_methods: list[dict[str, Any]] = []
    for degradation_report_name in (
        "pdf-degradation-v1-native-pdf-object-1.0.0-born-digital-safe-semantic-v4-20260806.json",
        "pdf-degradation-v1-opendataloader-2.5.0-local-fast-semantic-v4-20260806.json",
        "pdf-degradation-v1-docling-2.115.0-standard-fast-shared-gpu-quality-semantic-v4-20260806.json",
    ):
        degradation_report_path = BENCHMARK_REPORTS / degradation_report_name
        degradation_report = read_json(degradation_report_path, {})
        if not isinstance(degradation_report, dict) or not degradation_report.get("primary_metric"):
            continue
        profile = degradation_report.get("conversion_profile", {})
        primary = degradation_report.get("primary_metric", {})
        diagnostic = degradation_report.get("representation", {}).get("summary", {}).get("total", {})
        integrity = degradation_report.get("robustness", {}).get("page_and_resource_integrity", {}).get("summary", {}).get("total", {})
        accounting = degradation_report.get("page_accounting", {})
        degradation_methods.append(
            {
                "framework": str(profile.get("framework") or ""),
                "version": str(profile.get("version") or ""),
                "mode": str(profile.get("mode") or ""),
                "status": str(degradation_report.get("status") or ""),
                "score_eligible": bool(degradation_report.get("score_eligible")),
                "primary_semantic_score": float(primary.get("score") or 0),
                "primary_passed": int(primary.get("passed") or 0),
                "primary_total": int(primary.get("total") or 0),
                "diagnostic_all_checks_score": float(diagnostic.get("fact_check_rate") or 0),
                "integrity_score": float(integrity.get("fact_check_rate") or 0),
                "semantic_empty_pages": int(accounting.get("semantic_empty") or 0),
                "seconds_per_100_pages": float(profile.get("seconds_per_100_pages") or 0),
                "within_1800_seconds_per_100_pages": bool(profile.get("within_1800_seconds_per_100_pages")),
                "timing_authoritative": bool(profile.get("timing_authoritative", True)),
                "measurement_note": str(profile.get("measurement_note") or ""),
                "report": str(degradation_report_path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
            }
        )
    structure_method_matrix = read_json(
        BENCHMARK_REPORTS
        / "structure40-mineru-docling-same-page-matrix-v1-20260805.json",
        {},
    )
    structure_method_runs = {
        str(item.get("method") or ""): item
        for item in structure_method_matrix.get("method_runs", [])
        if isinstance(item, dict)
    }
    budgeted_structure_prerouter = read_json(
        BENCHMARK_REPORTS / "budgeted-structure-prerouter-oof-v1-20260805.json",
        {},
    )
    formula_repair_baseline = formula_repair.get("baseline", {})
    formula_repair_candidate = formula_repair.get("candidate", {})
    formula_repair_public = formula_repair.get("public_dev", {})
    progression_specs = [
        (
            "Raw / v2",
            BENCHMARK_REPORTS
            / "pdf-richtext-adversarial-v1.1-opendataloader-2.5.0-local-fast-normalizer-textblock-v2-fact-v5-20260731.json",
        ),
        (
            "对象层 v3",
            BENCHMARK_REPORTS
            / "pdf-richtext-adversarial-v1.1-opendataloader-2.5.0-local-fast-normalizer-pdf-object-v3-fact-v6-20260731.json",
        ),
        (
            "RTL / 空格 v4",
            BENCHMARK_REPORTS
            / "pdf-richtext-adversarial-v1.1-opendataloader-2.5.0-local-fast-normalizer-pdf-object-rtl-v4-fact-v7-20260731.json",
        ),
        (
            "公式语义 v5",
            BENCHMARK_REPORTS
            / "pdf-richtext-adversarial-v1.1-opendataloader-2.5.0-local-fast-normalizer-pdf-object-rtl-formula-v5-fact-v8-20260731.json",
        ),
        ("修正源 v1.2", solution_paths["semantic"]),
    ]
    progression: list[dict[str, Any]] = []
    for label, path in progression_specs:
        report = read_json(path, {})
        total = (
            report.get("representations", {})
            .get("normalized", {})
            .get("summary", {})
            .get("total", {})
        )
        if isinstance(total, dict) and int(total.get("total") or 0) > 0:
            progression.append(
                {
                    "label": label,
                    "passed": int(total.get("passed") or 0),
                    "total": int(total.get("total") or 0),
                    "rate": float(total.get("fact_check_rate") or 0),
                }
            )
    required_solution_files = [
        # Candidate-only probes must not gate the established solution status.
        # They are still exposed below when their reports exist, but a missing
        # optional experiment (for example the CPU Florence probe) must not
        # turn a previously valid fixture into an empty solution object.
        *[
            path
            for name, path in solution_paths.items()
            if name
            not in {
                "picture_semantics_cpu",
                "picture_semantics_cpu_fixed20",
                "formula_orphan_parenthesis",
                "docling_public_gap_preflight",
                "docling_adapter_cpu_smoke",
                "docling_2115_cpu_smoke",
            }
        ],
        region_gold_path,
        region_gold_review_path,
        resilient_v12_review_path,
        PROJECT_ROOT / "operations" / "docs" / "文档解析框架设计经验.html",
    ]
    solution_ready = (
        all(path.is_file() for path in required_solution_files)
        and solution_reports["semantic"].get("status") == "COMPLETED"
        and int(semantic_summary.get("passed") or 0)
        == int(semantic_summary.get("total") or 0)
        and solution_reports["performance"].get("status") == "COMPLETED"
        and bool(solution_reports["source"].get("passed"))
        and bool(solution_reports["visual"].get("passed"))
        and bool(solution_reports["geometry"].get("passed"))
        and solution_reports["public_dev"].get("schema_version") == "1.0"
        and int(public_summary.get("passed") or 0)
        == int(public_baseline_summary.get("passed") or -1)
        and int(public_summary.get("missing_page_count") or 0) == 0
        and int(public_summary.get("invalid_utf8_page_count") or 0) == 0
        and int(public_summary.get("evaluation_error_count") or 0) == 0
        and time_frontier.get("status") == "COMPLETED"
        and int(actual_100_page.get("source_pages") or 0) == 100
        and int(actual_100_page.get("represented_pages") or 0) == 100
        and bool(actual_100_page.get("within_budget_including_cold_start"))
        and int(actual_100_summary.get("fail") or 0) == 0
        and str(actual_100_page.get("replacement_characters")) == "0"
        and formula_repair.get("status") == "EXPERIMENTAL_NOT_PROMOTED"
        and formula_repair.get("promoted") is False
        and formula_residual_candidates.get("status") == "COMPLETED"
        and formula_residual_candidates.get("policy", {}).get(
            "candidate_replacement_performed"
        )
        is False
        and formula_residual_audit.get("status")
        == "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC"
        and formula_residual_audit.get("score_eligible") is False
        and picture_semantics.get("status")
        == "EXPERIMENTAL_AWAITING_HUMAN_GOLD"
        and picture_semantics.get("score_eligible") is False
        and picture_semantics.get("promoted") is False
        and picture_semantics_audit.get("status")
        == "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC"
        and picture_semantics_audit.get("score_eligible") is False
        and glm_picture_text.get("status") == "EXPERIMENTAL_AWAITING_HUMAN_GOLD"
        and glm_picture_text.get("score_eligible") is False
        and glm_picture_text.get("promoted") is False
        and glm_picture_text_audit.get("status")
        == "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC"
        and glm_picture_text_audit.get("score_eligible") is False
        and paddle_picture_regions.get("status")
        == "EXPERIMENTAL_AWAITING_HUMAN_GOLD"
        and paddle_picture_regions.get("score_eligible") is False
        and paddle_picture_regions.get("promoted") is False
        and paddle_picture_regions_audit.get("status")
        == "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC"
        and paddle_picture_regions_audit.get("score_eligible") is False
        and infinity_picture_regions.get("status")
        == "EXPERIMENTAL_AWAITING_HUMAN_GOLD"
        and infinity_picture_regions.get("score_eligible") is False
        and infinity_picture_regions.get("promoted") is False
        and infinity_picture_regions_audit.get("status")
        == "COMPLETED_NON_SCORING_VISUAL_DIAGNOSTIC"
        and infinity_picture_regions_audit.get("routing_decision")
        == "REJECT_FOR_PICTURE_REGION_TEXT_OR_SEMANTICS_PROFILE"
        and picture_candidate_bundle.get("status")
        == "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION"
        and picture_candidate_bundle.get("score_eligible") is False
        and picture_candidate_bundle.get("automatic_selection_performed") is False
    )
    if solution_ready:
        pdf_richtext_solution = {
            "status": "ACTUAL_100_PAGE_BUDGET_PASSED_WITH_QUALITY_WARNINGS",
            "title": "本地 PDF 高保真富文本转换方案",
            "semantic": {
                "passed": int(semantic_summary.get("passed") or 0),
                "total": int(semantic_summary.get("total") or 0),
                "rate": float(semantic_summary.get("fact_check_rate") or 0),
                "pages": int(
                    solution_reports["semantic"]
                    .get("benchmark", {})
                    .get("semantic_gold_pages")
                    or 0
                ),
                "normalization_losses": int(
                    solution_reports["semantic"]
                    .get("normalization", {})
                    .get("raw_pass_normalized_fail_count")
                    or 0
                ),
            },
            "performance": {
                "pages_passed": int(
                    performance_summary.get("pages_continuity_passed") or 0
                ),
                "pages_total": int(performance_summary.get("pages_total") or 0),
                "seconds_per_100_pages": float(
                    performance_time.get("wall_seconds_per_100_pages") or 0
                ),
                "budget_seconds_per_100_pages": float(
                    performance_time.get("budget_seconds_per_100_pages") or 0
                ),
                "blocks": int(performance_summary.get("blocks") or 0),
                "copy_controls": int(
                    performance_summary.get("copy_controls") or 0
                ),
                "invalid_unicode_documents": int(
                    performance_summary.get("invalid_unicode_documents") or 0
                ),
            },
            "public_dev": {
                "passed": int(public_summary.get("passed") or 0),
                "total": int(public_summary.get("total_tests") or 0),
                "score": float(public_summary.get("score") or 0),
                "pages_present": int(public_summary.get("present_pages") or 0),
                "pages_expected": int(public_summary.get("expected_pages") or 0),
                "baseline_passed": int(public_baseline_summary.get("passed") or 0),
                "regressions": 0,
                "invalid_utf8_pages": int(
                    public_summary.get("invalid_utf8_page_count") or 0
                ),
                "evaluation_errors": int(
                    public_summary.get("evaluation_error_count") or 0
                ),
            },
            "actual_100_page": {
                "case": str(actual_100_page.get("case") or ""),
                "source_pages": int(actual_100_page.get("source_pages") or 0),
                "represented_pages": int(
                    actual_100_page.get("represented_pages") or 0
                ),
                "warm_seconds": float(
                    actual_100_page.get("warm_service_seconds_per_100_pages")
                    or 0
                ),
                "cold_start_seconds": float(
                    actual_100_page.get("cold_start_observed_seconds") or 0
                ),
                "cold_total_seconds": float(
                    actual_100_page.get("cold_start_plus_conversion_seconds")
                    or 0
                ),
                "budget_seconds": float(
                    actual_100_page.get("strict_budget_seconds") or 0
                ),
                "budget_margin_seconds": float(
                    actual_100_page.get(
                        "budget_margin_including_cold_start_seconds"
                    )
                    or 0
                ),
                "within_budget": bool(
                    actual_100_page.get("within_budget_including_cold_start")
                ),
                "pass": int(actual_100_summary.get("pass") or 0),
                "warn": int(actual_100_summary.get("warn") or 0),
                "fail": int(actual_100_summary.get("fail") or 0),
                "blocks": int(actual_100_metrics.get("block_count") or 0),
                "formulas": int(actual_100_metrics.get("formula_count") or 0),
                "formula_failures": int(
                    actual_100_metrics.get("formula_structural_failures") or 0
                ),
                "katex_pass_rate": float(
                    actual_100_metrics.get("katex_pass_rate") or 0
                ),
                "tables": int(actual_100_metrics.get("table_count") or 0),
                "table_structure_coverage": actual_100_metrics.get(
                    "table_structure_coverage"
                ),
                "images": int(actual_100_metrics.get("image_count") or 0),
                "image_description_coverage": actual_100_metrics.get(
                    "image_description_coverage"
                ),
                "natural_language_coverage": float(
                    actual_100_metrics.get("natural_language_coverage") or 0
                ),
                "natural_language_review_rate": float(
                    actual_100_metrics.get("natural_language_review_rate") or 0
                ),
                "replacement_characters": int(
                    actual_100_page.get("replacement_characters") or 0
                ),
                "warnings": [
                    {
                        "name": str(item.get("name") or ""),
                        "detail": str(item.get("detail") or ""),
                    }
                    for item in actual_100_page.get("nonpass_checks", [])
                    if isinstance(item, dict)
                ],
            },
            "formula_repair_candidate": {
                "status": str(formula_repair.get("status") or ""),
                "promoted": bool(formula_repair.get("promoted")),
                "holdout_used": bool(formula_repair.get("holdout_used")),
                "gold_used_for_repairs": bool(
                    formula_repair.get("gold_used_for_repairs")
                ),
                "baseline_formulas": int(
                    formula_repair_baseline.get("formulas") or 0
                ),
                "candidate_formulas": int(
                    formula_repair_candidate.get("formulas") or 0
                ),
                "baseline_formula_failures": int(
                    formula_repair_baseline.get("formula_structural_failures")
                    or 0
                ),
                "candidate_formula_failures": int(
                    formula_repair_candidate.get("formula_structural_failures")
                    or 0
                ),
                "baseline_katex_failures": int(
                    formula_repair_baseline.get("katex_failures") or 0
                ),
                "candidate_katex_failures": int(
                    formula_repair_candidate.get("katex_failures") or 0
                ),
                "baseline_katex_pass_rate": float(
                    formula_repair_baseline.get("katex_pass_rate") or 0
                ),
                "candidate_katex_pass_rate": float(
                    formula_repair_candidate.get("katex_pass_rate") or 0
                ),
                "selected_repairs": int(
                    formula_repair_candidate.get("selected_repairs") or 0
                ),
                "rejected_repairs": int(
                    formula_repair_candidate.get("rejected_repairs") or 0
                ),
                "public_dev_passed": int(
                    formula_repair_public.get("passed") or 0
                ),
                "public_dev_total": int(
                    formula_repair_public.get("total") or 0
                ),
                "public_dev_regressions": int(
                    formula_repair_public.get("summary_regressions") or 0
                ),
                "public_dev_repair_triggers": int(
                    formula_repair_public.get("repair_triggers") or 0
                ),
                "claim_boundary": str(
                    formula_repair.get("claim_boundary") or ""
                ),
            },
            "formula_residual_routing": {
                "status": str(formula_residual_audit.get("status") or ""),
                "model": str(
                    formula_residual_candidates.get("model", {}).get("id") or ""
                ),
                "model_revision": str(
                    formula_residual_candidates.get("model", {}).get("revision")
                    or ""
                ),
                "items": int(formula_residual_candidates.get("expected_items") or 0),
                "completed": int(
                    formula_residual_candidates.get("completed_items") or 0
                ),
                "failed": int(formula_residual_candidates.get("failed_items") or 0),
                "model_load_seconds": float(
                    formula_residual_candidates.get("runtime", {}).get(
                        "model_load_seconds"
                    )
                    or 0
                ),
                "experiment_seconds": float(
                    formula_residual_candidates.get("elapsed_seconds") or 0
                ),
                "peak_vram_mib": float(
                    formula_residual_candidates.get("runtime", {}).get(
                        "peak_vram_bytes"
                    )
                    or 0
                )
                / 1024
                / 1024,
                "obvious_boundary_improvements": int(
                    formula_residual_audit.get("summary", {}).get(
                        "obvious_boundary_improvement_items"
                    )
                    or 0
                ),
                "unsafe_items": int(
                    formula_residual_audit.get("summary", {}).get(
                        "unsafe_or_materially_incorrect_items"
                    )
                    or 0
                ),
                "complex_2d_items": int(
                    formula_residual_audit.get("summary", {}).get(
                        "complex_2d_formula_items"
                    )
                    or 0
                ),
                "complex_2d_safe_items": int(
                    formula_residual_audit.get("summary", {}).get(
                        "complex_2d_formula_safe_items"
                    )
                    or 0
                ),
                "automatic_replacements": int(
                    formula_residual_audit.get("summary", {}).get(
                        "recommended_automatic_replacements"
                    )
                    or 0
                ),
                "score_eligible": bool(formula_residual_audit.get("score_eligible")),
                "routing_decision": str(
                    formula_residual_audit.get("routing_decision") or ""
                ),
                "claim_boundary": str(
                    formula_residual_audit.get("claim_boundary") or ""
                ),
            },
            "docling_public_gap_preflight": {
                "status": str(
                    docling_public_gap_preflight.get("status") or "NOT_RUN"
                ),
                "framework": str(
                    docling_public_gap_preflight.get("framework") or ""
                ),
                "version": str(
                    docling_public_gap_preflight.get("version") or ""
                ),
                "device": str(
                    docling_public_gap_preflight.get("device") or ""
                ),
                "ocr_engine": str(
                    docling_public_gap_preflight.get("ocr_engine") or ""
                ),
                "conversion_started": bool(
                    docling_public_gap_preflight.get("failure", {}).get(
                        "conversion_started"
                    )
                ),
                "predictions_present": int(
                    docling_public_gap_preflight.get("failure", {}).get(
                        "predictions_present"
                    )
                    or 0
                ),
                "onnxruntime_import": bool(
                    docling_public_gap_preflight.get(
                        "dependency_preflight", {}
                    ).get("onnxruntime_import")
                ),
                "network_install_attempted": bool(
                    docling_public_gap_preflight.get(
                        "dependency_preflight", {}
                    ).get("network_install_attempted")
                ),
                "output_pages": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "input_pages"
                    )
                    or 0
                ),
                "output_text_segments": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "text_segments"
                    )
                    or 0
                ),
                "output_pictures": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "pictures"
                    )
                    or 0
                ),
                "output_tables": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "tables"
                    )
                    or 0
                ),
                "replacement_characters": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "replacement_characters"
                    )
                    or 0
                ),
                "mojibake_markers": int(
                    docling_public_gap_preflight.get("smoke_output", {}).get(
                        "mojibake_markers"
                    )
                    or 0
                ),
                "full_run_status": str(
                    docling_full_candidate.get("status") or "NOT_RUN"
                ),
                "full_run_pages": int(
                    docling_full_candidate.get("input_pages") or 0
                ),
                "full_run_seconds_per_100_pages": docling_full_candidate.get(
                    "seconds_per_100_pages"
                ),
                "full_run_text_edit_dist": (
                    docling_full_candidate.get("official_evaluator") or {}
                ).get("text_block_edit_dist"),
                "full_run_formula_cdm": (
                    docling_full_candidate.get("official_evaluator") or {}
                ).get("display_formula_cdm"),
                "full_run_table_teds": (
                    docling_full_candidate.get("official_evaluator") or {}
                ).get("table_teds"),
                "full_run_reading_order_edit_dist": (
                    docling_full_candidate.get("official_evaluator") or {}
                ).get("reading_order_edit_dist"),
                "table_enabled_status": str(
                    docling_table_enabled.get("status") or "NOT_RUN"
                ),
                "full_run_table_cells": int(
                    docling_full_candidate.get("table_cells") or 0
                ),
                "full_run_table_nonempty_cells": int(
                    docling_full_candidate.get("table_nonempty_cells") or 0
                ),
                "full_run_pictures": int(
                    docling_full_candidate.get("pictures") or 0
                ),
                "no_tables_seconds_per_100_pages": docling_no_tables.get(
                    "seconds_per_100_pages"
                ),
                "no_tables_text_edit_dist": (
                    docling_no_tables.get("official_evaluator") or {}
                ).get("text_block_edit_dist"),
                "no_tables_formula_cdm": (
                    docling_no_tables.get("official_evaluator") or {}
                ).get("display_formula_cdm"),
                "no_tables_table_teds": (
                    docling_no_tables.get("official_evaluator") or {}
                ).get("table_teds"),
                "no_tables_reading_order_edit_dist": (
                    docling_no_tables.get("official_evaluator") or {}
                ).get("reading_order_edit_dist"),
                "adapter_cpu_smoke_status": str(
                    docling_adapter_cpu_smoke.get("status") or "NOT_RUN"
                ),
                "adapter_cpu_smoke_elapsed_seconds": docling_adapter_cpu_smoke.get(
                    "elapsed_seconds"
                ),
                "adapter_cpu_smoke_validation": {
                    "pass": int(
                        docling_adapter_cpu_smoke.get(
                            "validation_summary", {}
                        ).get("pass")
                        or 0
                    ),
                    "warn": int(
                        docling_adapter_cpu_smoke.get(
                            "validation_summary", {}
                        ).get("warn")
                        or 0
                    ),
                    "fail": int(
                        docling_adapter_cpu_smoke.get(
                            "validation_summary", {}
                        ).get("fail")
                        or 0
                    ),
                },
                "adapter_cpu_smoke_outputs": dict(
                    docling_adapter_cpu_smoke.get("outputs") or {}
                ),
                "adapter_cpu_smoke_replacement_characters": int(
                    docling_adapter_cpu_smoke.get("replacement_characters") or 0
                ),
                "adapter_cpu_smoke_mojibake_markers": int(
                    docling_adapter_cpu_smoke.get("mojibake_markers") or 0
                ),
                "adapter_cpu_smoke_score_eligible": bool(
                    docling_adapter_cpu_smoke.get("score_eligible")
                ),
                "adapter_cpu_smoke_claim_boundary": str(
                    docling_adapter_cpu_smoke.get("claim_boundary") or ""
                ),
                "candidate_2115_cpu_smoke_status": str(
                    docling_2115_cpu_smoke.get("status") or "NOT_RUN"
                ),
                "candidate_2115_cpu_smoke_elapsed_seconds": docling_2115_cpu_smoke.get(
                    "elapsed_seconds"
                ),
                "candidate_2115_cpu_smoke_equivalent_seconds_per_100_pages": docling_2115_cpu_smoke.get(
                    "equivalent_seconds_per_100_pages"
                ),
                "candidate_2115_cpu_smoke_validation": dict(
                    docling_2115_cpu_smoke.get("validation_summary") or {}
                ),
                "candidate_2115_cpu_smoke_normalized_output": dict(
                    docling_2115_cpu_smoke.get("normalized_output_shape") or {}
                ),
                "candidate_2115_cpu_smoke_promoted": bool(
                    docling_2115_cpu_smoke.get("promoted")
                ),
                "candidate_2115_cpu_smoke_claim_boundary": str(
                    docling_2115_cpu_smoke.get("claim_boundary") or ""
                ),
                "message": str(
                    docling_public_gap_preflight.get("failure", {}).get(
                        "message"
                    )
                    or ""
                ),
                "score_eligible": bool(
                    docling_public_gap_preflight.get("score_eligible")
                ),
                "claim_boundary": str(
                    docling_public_gap_preflight.get("claim_boundary") or ""
                ),
            },
            "formula_boundary_repair": {
                "status": str(formula_boundary_repair.get("status") or "NOT_RUN"),
                "promoted": bool(formula_boundary_repair.get("promoted")),
                "holdout_used": bool(formula_boundary_repair.get("holdout_used")),
                "baseline_formula_failures": int(
                    formula_boundary_repair.get("baseline", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "candidate_formula_failures": int(
                    formula_boundary_repair.get("candidate", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "baseline_katex_failures": int(
                    formula_boundary_repair.get("baseline", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "candidate_katex_failures": int(
                    formula_boundary_repair.get("candidate", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "selected_repairs": int(
                    formula_boundary_repair.get("candidate", {}).get(
                        "selected_repairs"
                    )
                    or 0
                ),
                "character_order_preserving_repairs": int(
                    formula_boundary_repair.get("candidate", {}).get(
                        "new_character_order_preserving_boundary_repairs"
                    )
                    or 0
                ),
                "public_dev_triggers": int(
                    formula_boundary_repair.get("zero_regression_probes", {})
                    .get("public_dev", {})
                    .get("new_rule_triggers")
                    or 0
                ),
                "synthetic_triggers": int(
                    formula_boundary_repair.get("zero_regression_probes", {})
                    .get("synthetic_v1_2", {})
                    .get("new_rule_triggers")
                    or 0
                ),
                "blocking_gaps": formula_boundary_repair.get("blocking_gaps", []),
                "claim_boundary": str(
                    formula_boundary_repair.get("claim_boundary") or ""
                ),
            },
            "formula_orphan_parenthesis_candidate": {
                "status": str(
                    formula_orphan_parenthesis.get("status") or "NOT_RUN"
                ),
                "promoted": bool(formula_orphan_parenthesis.get("promoted")),
                "holdout_used": bool(
                    formula_orphan_parenthesis.get("holdout_used")
                ),
                "gold_used_for_repairs": bool(
                    formula_orphan_parenthesis.get("gold_used_for_repairs")
                ),
                "baseline_formula_failures": int(
                    formula_orphan_parenthesis.get("baseline", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "candidate_formula_failures": int(
                    formula_orphan_parenthesis.get("candidate", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "baseline_katex_failures": int(
                    formula_orphan_parenthesis.get("baseline", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "candidate_katex_failures": int(
                    formula_orphan_parenthesis.get("candidate", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "selected_repairs": int(
                    formula_orphan_parenthesis.get("candidate", {}).get(
                        "selected_repairs"
                    )
                    or 0
                ),
                "rejected_repairs": int(
                    formula_orphan_parenthesis.get("candidate", {}).get(
                        "rejected_repairs"
                    )
                    or 0
                ),
                "validation": formula_orphan_parenthesis.get(
                    "candidate", {}
                ).get("validation", {}),
                "selected": formula_orphan_parenthesis.get("selected", []),
                "public_dev_status": str(
                    formula_orphan_parenthesis.get("public_dev", {}).get(
                        "status"
                    )
                    or "NOT_RUN"
                ),
                "synthetic_dev_status": str(
                    formula_orphan_parenthesis.get("synthetic_dev", {}).get(
                        "status"
                    )
                    or "NOT_RUN"
                ),
                "development_scan": {
                    "status": str(
                        formula_orphan_parenthesis.get("development_scan", {}).get(
                            "status"
                        )
                        or "NOT_RUN"
                    ),
                    "documents_scanned": int(
                        formula_orphan_parenthesis.get("development_scan", {}).get(
                            "documents_scanned"
                        )
                        or 0
                    ),
                    "new_rule_triggers": int(
                        formula_orphan_parenthesis.get("development_scan", {}).get(
                            "new_rule_triggers"
                        )
                        or 0
                    ),
                    "evaluation_errors": int(
                        formula_orphan_parenthesis.get("development_scan", {}).get(
                            "evaluation_errors"
                        )
                        or 0
                    ),
                },
                "score_eligible": False,
                "blocking_gaps": formula_orphan_parenthesis.get(
                    "blocking_gaps", []
                ),
                "claim_boundary": str(
                    formula_orphan_parenthesis.get("claim_boundary") or ""
                ),
            },
            "formula_mfr_comparison": {
                "status": str(
                    formula_three_provider_audit.get("status") or "NOT_RUN"
                ),
                "providers": [
                    {
                        "name": str(item.get("name") or ""),
                        "completed": int(item.get("completed") or 0),
                        "model_load_seconds": float(
                            item.get("model_load_seconds") or 0
                        ),
                        "inference_seconds": float(
                            item.get("inference_seconds") or 0
                        ),
                        "peak_vram_mib": float(item.get("peak_vram_mib") or 0),
                    }
                    for item in formula_three_provider_audit.get("providers", [])
                    if isinstance(item, dict)
                ],
                "regions": int(
                    formula_three_provider_audit.get("summary", {}).get("regions")
                    or 0
                ),
                "candidates": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "candidates"
                    )
                    or 0
                ),
                "nonempty_candidates": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "nonempty_candidates"
                    )
                    or 0
                ),
                "safe_recognition_replacements": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "safe_recognition_replacements"
                    )
                    or 0
                ),
                "safe_delimiter_only_repairs": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "safe_delimiter_only_repairs"
                    )
                    or 0
                ),
                "complex_2d_regions": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "complex_2d_regions"
                    )
                    or 0
                ),
                "complex_2d_regions_safe": int(
                    formula_three_provider_audit.get("summary", {}).get(
                        "complex_2d_regions_safe"
                    )
                    or 0
                ),
                "score_eligible": bool(
                    formula_three_provider_audit.get("score_eligible")
                ),
                "routing_decision": str(
                    formula_three_provider_audit.get("routing_decision") or ""
                ),
                "claim_boundary": str(
                    formula_three_provider_audit.get("claim_boundary") or ""
                ),
            },
            "formula_visual_fallback": {
                "status": str(
                    formula_visual_fallback_browser.get("status") or "NOT_RUN"
                ),
                "browsers": len(
                    formula_visual_fallback_browser.get("browsers", [])
                ),
                "formula_blocks": int(
                    (
                        formula_visual_fallback_browser.get("browsers", [{}])[0]
                        if formula_visual_fallback_browser.get("browsers")
                        else {}
                    )
                    .get("structure", {})
                    .get("formulaBlocks")
                    or 0
                ),
                "rendered_katex": int(
                    (
                        formula_visual_fallback_browser.get("browsers", [{}])[0]
                        if formula_visual_fallback_browser.get("browsers")
                        else {}
                    )
                    .get("structure", {})
                    .get("renderedKatex")
                    or 0
                ),
                "source_fallbacks": int(
                    (
                        formula_visual_fallback_browser.get("browsers", [{}])[0]
                        if formula_visual_fallback_browser.get("browsers")
                        else {}
                    )
                    .get("structure", {})
                    .get("formulaVisualFallbacks")
                    or 0
                ),
                "review_only_copy_blocks": int(
                    (
                        formula_visual_fallback_browser.get("browsers", [{}])[0]
                        if formula_visual_fallback_browser.get("browsers")
                        else {}
                    )
                    .get("structure", {})
                    .get("reviewOnlyCopyBlocks")
                    or 0
                ),
                "fallback_images_complete": bool(
                    (
                        formula_visual_fallback_browser.get("browsers", [{}])[0]
                        if formula_visual_fallback_browser.get("browsers")
                        else {}
                    )
                    .get("structure", {})
                    .get("fallbackImagesComplete")
                ),
                "katex_or_source_fallback_gate": bool(
                    formula_visual_fallback_browser.get("gates", {}).get(
                        "every_formula_block_has_katex_or_source_fallback"
                    )
                ),
                "replacement_characters": sum(
                    int(item.get("structure", {}).get("replacementCharacters") or 0)
                    for item in formula_visual_fallback_browser.get("browsers", [])
                    if isinstance(item, dict)
                ),
                "score_eligible": False,
                "promoted": False,
                "claim_boundary": str(
                    formula_visual_fallback_browser.get("claim_boundary") or ""
                ),
            },
            "acceptance_contract": {
                "id": str(acceptance_contract.get("contract_id") or ""),
                "status": str(acceptance_contract.get("status") or "NOT_FOUND"),
                "overall": str(
                    acceptance_contract.get("current_evidence_snapshot", {}).get(
                        "overall"
                    )
                    or "UNMEASURED"
                ),
                "required_dimensions": len(
                    acceptance_contract.get("required_dimensions", [])
                ),
                "non_quality_gates": len(
                    acceptance_contract.get("non_quality_gates", [])
                ),
                "budget_seconds_per_100_pages": int(
                    acceptance_contract.get("budget", {}).get(
                        "maximum_wall_seconds"
                    )
                    or 0
                ),
                "universal_claim": str(
                    acceptance_contract.get("promotion_policy", {}).get(
                        "universal_100_percent_claim"
                    )
                    or ""
                ),
                "fixed_suite_claim": str(
                    acceptance_contract.get("promotion_policy", {}).get(
                        "fixed_suite_100_percent_claim"
                    )
                    or ""
                ),
                "proved": acceptance_contract.get(
                    "current_evidence_snapshot", {}
                ).get("proved", []),
                "not_proved": acceptance_contract.get(
                    "current_evidence_snapshot", {}
                ).get("not_proved", []),
            },
            "sample_expansion": {
                "status": "IN_PROGRESS_NOT_SCORE_ELIGIBLE",
                "local_unique_documents": int(
                    local_pdf_inventory.get("summary", {}).get(
                        "unique_documents"
                    )
                    or 0
                ),
                "local_pages": int(
                    local_pdf_inventory.get("summary", {}).get("pages") or 0
                ),
                "local_duplicates": int(
                    local_pdf_inventory.get("summary", {}).get("duplicates") or 0
                ),
                "structure_documents": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "pdf_parseable_documents"
                    )
                    or 0
                ),
                "structure_pages": int(
                    pdfjs_structure_pack.get("summary", {}).get("pages") or 0
                ),
                "documents_with_annotations": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "documents_with_annotations"
                    )
                    or 0
                ),
                "annotation_subtypes": len(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "annotation_subtypes", []
                    )
                ),
                "documents_with_acroform": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "documents_with_acroform"
                    )
                    or 0
                ),
                "form_fields": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "form_fields"
                    )
                    or 0
                ),
                "documents_with_xfa": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "documents_with_xfa"
                    )
                    or 0
                ),
                "documents_with_structure_tree": int(
                    pdfjs_structure_pack.get("summary", {}).get(
                        "documents_with_structure_tree"
                    )
                    or 0
                ),
                "semantic_gold_added": 0,
                "claim_boundary": str(
                    pdfjs_structure_pack.get("claim_boundary") or ""
                ),
            },
            "degradation_matrix": {
                "status": str(degradation_manifest.get("status") or "NOT_BUILT"),
                "independent_source_pages": int(degradation_manifest.get("summary", {}).get("independent_source_pages") or 0),
                "derived_pages": int(degradation_manifest.get("summary", {}).get("derived_pages") or 0),
                "transforms": [
                    str(item.get("id") or "")
                    for item in degradation_manifest.get("transforms", [])
                    if isinstance(item, dict)
                ],
                "methods": degradation_methods,
                "gpu_ocr_status": str(
                    degradation_manifest.get("evaluation", {}).get("gpu_ocr_status")
                    or "NOT_RUN"
                ),
                "derived_pages_are_not_independent_samples": True,
                "primary_metric": "semantic_core_fact_check_rate",
                "selected8_runtime_gate": {
                    "status": str(
                        selected8_runtime_gate.get("status") or "NOT_RUN"
                    ),
                    "selected_count": int(
                        selected8_runtime_gate.get("selected_count") or 0
                    ),
                    "timing_authoritative": bool(
                        selected8_runtime_gate.get("preflight", {}).get(
                            "timing_authoritative"
                        )
                    ),
                    "conversion_started": bool(
                        selected8_runtime_gate.get("preflight", {}).get(
                            "conversion_started"
                        )
                    ),
                    "blockers": selected8_runtime_gate.get("blockers", []),
                    "report": selected8_runtime_gate_report,
                },
                "claim_boundary": str(degradation_manifest.get("claim_boundary") or ""),
            },
            "consensus_safe_fusion": {
                "status": str(consensus_safe_fusion.get("status") or "NOT_RUN"),
                "selection_mode": str(
                    consensus_safe_fusion.get("policy", {}).get("selection_mode")
                    or "consensus-safe"
                ),
                "documents": int(consensus_safe_fusion.get("completed_documents") or 0),
                "elapsed_seconds": float(consensus_safe_fusion.get("elapsed_seconds") or 0.0),
                "safe_consensus_selections": int(
                    sum(
                        int((record.get("fusion") or {}).get("safe_consensus_count") or 0)
                        for record in consensus_safe_fusion.get("records", [])
                        if isinstance(record, dict)
                    )
                ),
                "selection_rejected": int(
                    sum(
                        int((record.get("fusion") or {}).get("selection_rejected_count") or 0)
                        for record in consensus_safe_fusion.get("records", [])
                        if isinstance(record, dict)
                    )
                ),
                "conflicts": int(
                    sum(
                        int((record.get("fusion") or {}).get("conflict_count") or 0)
                        for record in consensus_safe_fusion.get("records", [])
                        if isinstance(record, dict)
                    )
                ),
                "candidate_only": int(
                    sum(
                        int((record.get("fusion") or {}).get("candidate_only_count") or 0)
                        for record in consensus_safe_fusion.get("records", [])
                        if isinstance(record, dict)
                    )
                ),
                "documents_requiring_review": int(
                    sum(
                        1
                        for record in consensus_safe_fusion.get("records", [])
                        if isinstance(record, dict)
                        and bool((record.get("fusion") or {}).get("requires_review"))
                    )
                ),
                "gold_used": bool(
                    consensus_safe_fusion.get("policy", {}).get("gold_used_for_decisions")
                ),
                "score_eligible": False,
                "report": "benchmarks/runs/olmocr-dev-20260806/infinity-consensus-safe-4way-v4/experiment.json",
                "claim_boundary": (
                    "Strict two-auxiliary agreement is an unscored candidate signal. "
                    "It does not prove semantic correctness, does not replace Human Gold, "
                    "and image semantics are never auto-selected."
                ),
            },
            "docx_export": {
                "status": str(
                    docx_readiness.get("status")
                    or "STRUCTURE_VERIFIED_VISUAL_RENDER_BLOCKED"
                ),
                "local_artifact": str(
                    docx_readiness.get("local_artifact") or "document.docx"
                ),
                "debug_archive_member": (
                    "document.docx"
                    if bool(
                        docx_readiness.get("publication", {}).get(
                            "debug_archive_member"
                        )
                    )
                    else ""
                ),
                "structure_test": str(
                    docx_readiness.get("structure", {}).get("test_file")
                    or "tests/test_docx_export.py"
                ),
                "exporter": str(
                    docx_readiness.get("exporter")
                    or "pipeline/export/docx_export.py"
                ),
                "supports": list(
                    docx_readiness.get("structure", {}).get("mixed_content")
                    or [
                        "text",
                        "rich_spans",
                        "latex_source",
                        "images",
                        "tables_and_spans",
                        "review_markers",
                    ]
                ),
                "structure_verified": bool(
                    str(
                        docx_readiness.get("structure", {}).get("status") or ""
                    )
                    == "PASS"
                    and (PROJECT_ROOT / "pipeline" / "export" / "docx_export.py").is_file()
                    and (PROJECT_ROOT / "operations" / "tests" / "test_docx_export.py").is_file()
                ),
                "visual_render_available": bool(
                    str(docx_visual.get("status") or "") == "PASS"
                    or docx_wps_visual_pass
                ),
                "visual_render_status": str(
                    docx_visual.get("status") or "UNMEASURED"
                ),
                "visual_render_renderer": str(
                    docx_visual.get("renderer") or ""
                ),
                "visual_render_scope": (
                    "Windows WPS fixture"
                    if docx_wps_visual_pass
                    else "none"
                ),
                "remote_protocol_role": bool(
                    docx_readiness.get("publication", {}).get(
                        "remote_protocol_role"
                    )
                ),
                "score_eligible": bool(docx_readiness.get("score_eligible")),
                "local_export_audit_status": str(
                    richtext_export_audit.get("status") or "NOT_RUN"
                ),
                "local_export_audit_blocks": int(
                    richtext_export_audit.get("blocks") or 0
                ),
                "local_export_audit_html_blocks": int(
                    richtext_export_audit.get("html_block_ids") or 0
                ),
                "local_export_audit_docx_blocks": int(
                    richtext_export_audit.get("docx_block_ids") or 0
                ),
                "local_export_audit_copy_controls": int(
                    richtext_export_audit.get("segmented_copy_controls") or 0
                ),
                "local_export_audit_tables": int(
                    richtext_export_audit.get("json_table_blocks") or 0
                ),
                "local_export_audit_span_tables": int(
                    richtext_export_audit.get("json_tables_with_nontrivial_spans") or 0
                ),
                "local_export_audit_markdown_html_tables": int(
                    richtext_export_audit.get("markdown_html_table_count") or 0
                ),
                "local_export_audit_markdown_span_preserved": bool(
                    (richtext_export_audit.get("checks") or {}).get(
                        "markdown_span_tables_preserved"
                    )
                ),
                "local_export_audit_html_rowspans": int(
                    richtext_export_audit.get("html_rowspan_count") or 0
                ),
                "local_export_audit_html_colspans": int(
                    richtext_export_audit.get("html_colspan_count") or 0
                ),
                "local_export_audit_docx_vmerge_restart": int(
                    richtext_export_audit.get("docx_vmerge_restart_count") or 0
                ),
                "local_export_audit_docx_vmerge_continue": int(
                    richtext_export_audit.get("docx_vmerge_continue_count") or 0
                ),
                "local_export_audit_docx_gridspans": int(
                    richtext_export_audit.get("docx_gridspan_count") or 0
                ),
                "local_export_audit_report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-richtext-export-audit-20260806.json",
                "claim_boundary": str(
                    docx_readiness.get("claim_boundary")
                    or "DOCX remains an unscored editable rich-text projection."
                ),
                "report": "benchmarks/reports/docx-export-readiness-20260806.json",
            },
            "completion_audit": {
                "overall": str(completion_audit.get("overall") or "UNMEASURED"),
                "release_ready": bool(completion_audit.get("release_ready")),
                "as_of": str(completion_audit.get("as_of") or ""),
                "claim_boundary": str(completion_audit.get("claim_boundary") or ""),
                "requirements": [
                    {
                        "id": str(item.get("id") or ""),
                        "label": str(item.get("label") or ""),
                        "status": str(item.get("status") or "UNMEASURED"),
                        "scope": str(item.get("scope") or ""),
                        "evidence": str(item.get("evidence") or ""),
                        "report": str(item.get("report") or ""),
                    }
                    for item in completion_audit.get("requirements", [])
                    if isinstance(item, dict)
                ],
                "blocking_conditions": [
                    str(item)
                    for item in completion_audit.get("blocking_conditions", [])
                    if str(item).strip()
                ],
                "report": "benchmarks/reports/pdf-richtext-completion-audit-20260806.json",
            },
            "native_object_fallback": {
                "status": str(native_object_fallback.get("status") or "NOT_RUN"),
                "structure_documents": int(
                    pdf_object_structure.get("summary", {}).get("documents") or 0
                ),
                "generic_annotation_recall": float(
                    pdf_object_structure.get("summary", {}).get(
                        "generic_annotation_recall"
                    )
                    or 0
                ),
                "xfa_preserved": int(
                    pdf_object_structure.get("summary", {}).get(
                        "observed_xfa_documents"
                    )
                    or 0
                ),
                "structure_trees_preserved": int(
                    pdf_object_structure.get("summary", {}).get(
                        "observed_structure_tree_documents"
                    )
                    or 0
                ),
                "representative_documents": int(
                    native_object_fallback.get("summary", {}).get("documents") or 0
                ),
                "representative_blocks": int(
                    native_object_fallback.get("summary", {}).get("blocks") or 0
                ),
                "form_field_blocks": int(
                    native_object_fallback.get("summary", {}).get(
                        "form_field_blocks"
                    )
                    or 0
                ),
                "representative_facsimile_pages": int(
                    native_object_fallback.get("summary", {}).get(
                        "facsimile_pages"
                    )
                    or 0
                ),
                "representative_seconds": float(
                    native_object_fallback.get("summary", {}).get(
                        "elapsed_seconds"
                    )
                    or 0
                ),
                "pages_100": int(
                    native_object_100p.get("summary", {}).get("pages") or 0
                ),
                "end_to_end_seconds_100p": float(
                    native_object_100p.get("summary", {}).get(
                        "end_to_end_seconds"
                    )
                    or 0
                ),
                "review_pages_100p": int(
                    native_object_100p.get("summary", {}).get(
                        "pages_requiring_review"
                    )
                    or 0
                ),
                "undecodable_glyphs_100p": int(
                    native_object_100p.get("summary", {}).get(
                        "undecodable_glyphs"
                    )
                    or 0
                ),
                "replacement_characters_100p": int(
                    native_object_100p.get("summary", {}).get(
                        "replacement_characters"
                    )
                    or 0
                ),
                "promoted": False,
                "claim_boundary": str(
                    native_object_100p.get("claim_boundary") or ""
                ),
            },
            "resilient_local_pdf": {
                "status": str(resilient_local_pdf.get("status") or "NOT_RUN"),
                "matrix_samples": int(
                    resilient_local_pdf.get("matrix", {}).get("samples") or 0
                ),
                "matrix_attempts": int(
                    resilient_local_pdf.get("matrix", {}).get("attempts") or 0
                ),
                "matrix_completed": int(
                    resilient_local_pdf.get("matrix", {})
                    .get("profile", {})
                    .get("completed")
                    or 0
                ),
                "matrix_needs_review": int(
                    resilient_local_pdf.get("matrix", {})
                    .get("profile", {})
                    .get("needs_review")
                    or 0
                ),
                "matrix_failed": int(
                    resilient_local_pdf.get("matrix", {})
                    .get("profile", {})
                    .get("failed")
                    or 0
                ),
                "selected_routes": dict(
                    resilient_local_pdf.get("matrix", {})
                    .get("profile", {})
                    .get("selected_routes")
                    or {}
                ),
                "matrix_facsimile_pages": int(
                    resilient_local_pdf.get("matrix", {})
                    .get("profile", {})
                    .get("facsimile_pages")
                    or 0
                ),
                "pages_100": int(
                    resilient_local_pdf.get("hundred_page", {}).get("pages") or 0
                ),
                "end_to_end_seconds_100p": float(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "end_to_end_seconds"
                    )
                    or 0
                ),
                "blocks_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get("blocks") or 0
                ),
                "review_blocks_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "review_blocks"
                    )
                    or 0
                ),
                "facsimile_pages_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "facsimile_pages"
                    )
                    or 0
                ),
                "replacement_characters_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "replacement_characters"
                    )
                    or 0
                ),
                "semantic_critical_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "semantic_probe_critical_count"
                    )
                    or 0
                ),
                "semantic_warnings_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "semantic_probe_warning_count"
                    )
                    or 0
                ),
                "coverage_supplement_pages_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "native_text_coverage_supplement_pages"
                    )
                    or 0
                ),
                "undecodable_glyphs_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "undecodable_glyphs"
                    )
                    or 0
                ),
                "formula_specialist_blocks_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "formula_specialist_blocks"
                    )
                    or 0
                ),
                "formula_specialist_pages_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "formula_specialist_pages"
                    )
                    or 0
                ),
                "formula_source_fallbacks_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "formula_source_visual_fallbacks"
                    )
                    or 0
                ),
                "formula_structural_failures_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "katex_failures_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "glyphs_referenced_to_formula_specialist_100p": int(
                    resilient_local_pdf.get("hundred_page", {}).get(
                        "glyphs_referenced_to_formula_specialist"
                    )
                    or 0
                ),
                "resource_profile_status": str(
                    resilient_local_pdf.get("resource_profile", {}).get("status")
                    or "NOT_RUN"
                ),
                "resource_wall_seconds_100p": float(
                    resilient_local_pdf.get("resource_profile", {}).get(
                        "wall_seconds"
                    )
                    or 0
                ),
                "ram_peak_bytes_100p": int(
                    resilient_local_pdf.get("resource_profile", {})
                    .get("memory", {})
                    .get("peak_used_bytes")
                    or 0
                ),
                "ram_delta_bytes_100p": int(
                    resilient_local_pdf.get("resource_profile", {})
                    .get("memory", {})
                    .get("peak_delta_bytes")
                    or 0
                ),
                "vram_peak_mib_100p": int(
                    (
                        resilient_local_pdf.get("resource_profile", {}).get(
                            "gpu", [{}]
                        )
                        or [{}]
                    )[0].get("peak_memory_used_mib")
                    or 0
                ),
                "vram_delta_mib_100p": int(
                    (
                        resilient_local_pdf.get("resource_profile", {}).get(
                            "gpu", [{}]
                        )
                        or [{}]
                    )[0].get("peak_memory_delta_mib")
                    or 0
                ),
                "gpu_peak_utilization_100p": int(
                    (
                        resilient_local_pdf.get("resource_profile", {}).get(
                            "gpu", [{}]
                        )
                        or [{}]
                    )[0].get("peak_utilization_percent")
                    or 0
                ),
                "disk_peak_bytes_100p": int(
                    resilient_local_pdf.get("resource_profile", {})
                    .get("disk", {})
                    .get("peak_run_directory_bytes")
                    or 0
                ),
                "promoted": False,
                "matrix_status": str(
                    structure_conversion_matrix.get("status") or "NOT_RUN"
                ),
                "development_selected8_composite": {
                    "status": str(
                        resilient_selected8_composite.get("status") or "NOT_RUN"
                    ),
                    "pages": int(
                        resilient_selected8_composite.get("quality", {}).get("pages")
                        or 0
                    ),
                    "represented_pages": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "represented_pages"
                        )
                        or 0
                    ),
                    "run_status": str(
                        resilient_selected8_composite.get("quality", {}).get(
                            "run_status"
                        )
                        or "NOT_RUN"
                    ),
                    "wall_seconds": float(
                        resilient_selected8_composite.get("runtime", {}).get(
                            "wall_seconds"
                        )
                        or 0
                    ),
                    "adapter_seconds": float(
                        resilient_selected8_composite.get("quality", {}).get(
                            "adapter_seconds"
                        )
                        or 0
                    ),
                    "blocks": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "blocks"
                        )
                        or 0
                    ),
                    "facsimile_pages": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "facsimile_pages"
                        )
                        or 0
                    ),
                    "semantic_critical": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "semantic_critical"
                        )
                        or 0
                    ),
                    "semantic_warnings": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "semantic_warnings"
                        )
                        or 0
                    ),
                    "katex_failures": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "katex_failures"
                        )
                        or 0
                    ),
                    "undecodable_glyphs": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "undecodable_glyphs"
                        )
                        or 0
                    ),
                    "replacement_characters": int(
                        resilient_selected8_composite.get("quality", {}).get(
                            "unicode_replacement_characters"
                        )
                        or 0
                    ),
                    "validation": dict(
                        resilient_selected8_composite.get("quality", {}).get(
                            "validation"
                        )
                        or {}
                    ),
                    "resource_profile_status": str(
                        resilient_selected8_composite.get("status") or "NOT_RUN"
                    ),
                    "ram_peak_delta_bytes": int(
                        resilient_selected8_composite.get("memory", {}).get(
                            "peak_delta_bytes"
                        )
                        or 0
                    ),
                    "vram_peak_delta_mib": int(
                        (
                            resilient_selected8_composite.get("gpu", [{}]) or [{}]
                        )[0].get("peak_memory_delta_mib")
                        or 0
                    ),
                    "gpu_peak_utilization": int(
                        (
                            resilient_selected8_composite.get("gpu", [{}]) or [{}]
                        )[0].get("peak_utilization_percent")
                        or 0
                    ),
                    "disk_peak_bytes": int(
                        resilient_selected8_composite.get("disk", {}).get(
                            "peak_run_directory_bytes"
                        )
                        or 0
                    ),
                    "score_eligible": False,
                    "holdout": False,
                    "claim_boundary": str(
                        resilient_selected8_composite.get("claim_boundary") or ""
                    ),
                },
                "development_selected8_vllm_fixed": {
                    "status": str(
                        resilient_selected8_composite_vllm_fixed.get("status")
                        or "NOT_RUN"
                    ),
                    "pages": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "pages"
                        )
                        or 0
                    ),
                    "represented_pages": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "represented_pages"
                        )
                        or 0
                    ),
                    "run_status": str(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "run_status"
                        )
                        or "NOT_RUN"
                    ),
                    "wall_seconds": float(
                        resilient_selected8_composite_vllm_fixed.get("runtime", {}).get(
                            "wall_seconds"
                        )
                        or 0
                    ),
                    "adapter_seconds": float(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "adapter_seconds"
                        )
                        or 0
                    ),
                    "blocks": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "blocks"
                        )
                        or 0
                    ),
                    "facsimile_pages": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "facsimile_pages"
                        )
                        or 0
                    ),
                    "formula_specialist_completed": bool(
                        resilient_selected8_composite_vllm_fixed.get("quality", {})
                        .get("formula_specialist", {})
                        .get("status")
                        == "COMPLETED"
                    ),
                    "formula_blocks_added": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {})
                        .get("formula_specialist", {})
                        .get("formula_blocks_added")
                        or 0
                    ),
                    "formula_pages": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {})
                        .get("formula_specialist", {})
                        .get("pages_with_formulas")
                        or 0
                    ),
                    "semantic_critical": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "semantic_critical"
                        )
                        or 0
                    ),
                    "semantic_warnings": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "semantic_warnings"
                        )
                        or 0
                    ),
                    "formula_structural_failures": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "formula_structural_failures"
                        )
                        or 0
                    ),
                    "katex_failures": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "katex_failures"
                        )
                        or 0
                    ),
                    "replacement_characters": int(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "unicode_replacement_characters"
                        )
                        or 0
                    ),
                    "validation": dict(
                        resilient_selected8_composite_vllm_fixed.get("quality", {}).get(
                            "validation"
                        )
                        or {}
                    ),
                    "ram_peak_delta_bytes": int(
                        resilient_selected8_composite_vllm_fixed.get("memory", {}).get(
                            "peak_delta_bytes"
                        )
                        or 0
                    ),
                    "vram_peak_delta_mib": int(
                        (
                            resilient_selected8_composite_vllm_fixed.get("gpu", [{}])
                            or [{}]
                        )[0].get("peak_memory_delta_mib")
                        or 0
                    ),
                    "gpu_peak_utilization": int(
                        (
                            resilient_selected8_composite_vllm_fixed.get("gpu", [{}])
                            or [{}]
                        )[0].get("peak_utilization_percent")
                        or 0
                    ),
                    "formula_alignment": {
                        "status": str(
                            resilient_selected8_formula_alignment.get("status")
                            or "NOT_RUN"
                        ),
                        "reference_count": int(
                            resilient_selected8_formula_alignment.get("reference", {}).get(
                                "formulas"
                            )
                            or 0
                        ),
                        "candidate_blocks": int(
                            resilient_selected8_formula_alignment.get("candidate", {}).get(
                                "formula_blocks"
                            )
                            or 0
                        ),
                        "expanded_lines": int(
                            resilient_selected8_formula_alignment.get("candidate", {}).get(
                                "expanded_formula_lines"
                            )
                            or 0
                        ),
                        "expanded_matched": int(
                            resilient_selected8_formula_alignment.get("metrics", {}).get(
                                "expanded_reference_matched"
                            )
                            or 0
                        ),
                        "expanded_coverage": float(
                            resilient_selected8_formula_alignment.get("metrics", {}).get(
                                "expanded_reference_coverage"
                            )
                            or 0
                        ),
                        "score_eligible": False,
                        "claim_boundary": str(
                            resilient_selected8_formula_alignment.get("claim_boundary")
                            or ""
                        ),
                    },
                    "score_eligible": False,
                    "holdout": False,
                    "claim_boundary": str(
                        resilient_selected8_composite_vllm_fixed.get("claim_boundary")
                        or ""
                    ),
                },
                "post_holdout_vllm_fixed_diagnostic": {
                    "status": str(
                        post_holdout_vllm_diagnostic.get("status") or "NOT_RUN"
                    ),
                    "pages": int(
                        post_holdout_vllm_diagnostic.get("input", {}).get("pages")
                        or 0
                    ),
                    "elapsed_seconds": float(
                        post_holdout_vllm_diagnostic.get("execution", {}).get(
                            "elapsed_seconds_observed"
                        )
                        or 0
                    ),
                    "page_level_semantic_outputs": int(
                        post_holdout_vllm_diagnostic.get("execution", {}).get(
                            "page_level_semantic_outputs"
                        )
                        or 0
                    ),
                    "facsimile_pages_created": int(
                        post_holdout_vllm_diagnostic.get("execution", {}).get(
                            "facsimile_pages_created"
                        )
                        or 0
                    ),
                    "gpu_memory_used_mib": int(
                        post_holdout_vllm_diagnostic.get("resource_observation", {}).get(
                            "gpu_memory_used_mib_at_last_check"
                        )
                        or 0
                    ),
                    "gpu_memory_total_mib": int(
                        post_holdout_vllm_diagnostic.get("resource_observation", {}).get(
                            "gpu_memory_total_mib"
                        )
                        or 0
                    ),
                    "gpu_utilization_percent": int(
                        post_holdout_vllm_diagnostic.get("resource_observation", {}).get(
                            "gpu_utilization_percent_at_last_check"
                        )
                        or 0
                    ),
                    "official_holdout_unchanged": bool(
                        post_holdout_vllm_diagnostic.get("sealed_holdout_boundary", {}).get(
                            "official_round_unchanged"
                        )
                    ),
                    "score_eligible": False,
                    "claim_boundary": str(
                        post_holdout_vllm_diagnostic.get("interpretation", {}).get(
                            "claim_boundary"
                        )
                        or ""
                    ),
                    "report": "benchmarks/reports/omnidocbench-holdout50-vllm-fixed-diagnostic-20260806.json",
                },
                "paddle_cpu_layout_selected8": {
                    "status": str(
                        paddle_cpu_layout_selected8.get("status") or "NOT_RUN"
                    ),
                    "pages": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get("pages")
                        or 0
                    ),
                    "represented_pages": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "represented_pages"
                        )
                        or 0
                    ),
                    "wall_seconds": float(
                        paddle_cpu_layout_selected8.get("runtime", {}).get(
                            "wall_seconds"
                        )
                        or 0
                    ),
                    "adapter_seconds": float(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "adapter_seconds"
                        )
                        or 0
                    ),
                    "blocks": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get("blocks")
                        or 0
                    ),
                    "formula_blocks": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "formula_count"
                        )
                        or 0
                    ),
                    "formula_structural_failures": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "formula_structural_failures"
                        )
                        or 0
                    ),
                    "katex_failures": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "katex_failures"
                        )
                        or 0
                    ),
                    "tables": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "table_count"
                        )
                        or 0
                    ),
                    "images": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "image_count"
                        )
                        or 0
                    ),
                    "image_description_coverage": float(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "image_description_coverage"
                        )
                        or 0
                    ),
                    "natural_language_coverage": float(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "natural_language_coverage"
                        )
                        or 0
                    ),
                    "natural_language_review_rate": float(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "natural_language_review_rate"
                        )
                        or 0
                    ),
                    "ram_peak_delta_bytes": int(
                        paddle_cpu_layout_selected8.get("memory", {}).get(
                            "peak_delta_bytes"
                        )
                        or 0
                    ),
                    "vram_peak_delta_mib": int(
                        (
                            paddle_cpu_layout_selected8.get("gpu", [{}]) or [{}]
                        )[0].get("peak_memory_delta_mib")
                        or 0
                    ),
                    "gpu_peak_utilization": int(
                        (
                            paddle_cpu_layout_selected8.get("gpu", [{}]) or [{}]
                        )[0].get("peak_utilization_percent")
                        or 0
                    ),
                    "replacement_characters": int(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "unicode_replacement_characters"
                        )
                        or 0
                    ),
                    "validation": dict(
                        paddle_cpu_layout_selected8.get("quality", {}).get(
                            "validation"
                        )
                        or {}
                    ),
                    "score_eligible": False,
                    "holdout": False,
                    "claim_boundary": str(
                        paddle_cpu_layout_selected8.get("claim_boundary") or ""
                    ),
                    "report": "benchmarks/reports/paddle-vllm-cpu-layout-selected8-diagnostic-20260806.json",
                },
                "paddle_cpu_layout_holdout50": {
                    "status": str(
                        paddle_cpu_layout_holdout50.get("status") or "NOT_RUN"
                    ),
                    "pages": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get("pages")
                        or 0
                    ),
                    "represented_pages": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "represented_pages"
                        )
                        or 0
                    ),
                    "wall_seconds": float(
                        paddle_cpu_layout_holdout50.get("runtime", {}).get(
                            "wall_seconds"
                        )
                        or 0
                    ),
                    "adapter_seconds": float(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "adapter_seconds"
                        )
                        or 0
                    ),
                    "linear_100p_seconds": float(
                        paddle_cpu_layout_holdout50.get("runtime", {}).get(
                            "wall_seconds"
                        )
                        or 0
                    )
                    * 2,
                    "blocks": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get("blocks")
                        or 0
                    ),
                    "formulas": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "formula_count"
                        )
                        or 0
                    ),
                    "tables": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "table_count"
                        )
                        or 0
                    ),
                    "images": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "image_count"
                        )
                        or 0
                    ),
                    "formula_structural_failures": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "formula_structural_failures"
                        )
                        or 0
                    ),
                    "katex_failures": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "katex_failures"
                        )
                        or 0
                    ),
                    "image_description_coverage": float(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "image_description_coverage"
                        )
                        or 0
                    ),
                    "natural_language_coverage": float(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "natural_language_coverage"
                        )
                        or 0
                    ),
                    "natural_language_review_rate": float(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "natural_language_review_rate"
                        )
                        or 0
                    ),
                    "ram_peak_delta_bytes": int(
                        paddle_cpu_layout_holdout50.get("memory", {}).get(
                            "peak_delta_bytes"
                        )
                        or 0
                    ),
                    "vram_peak_delta_mib": int(
                        (
                            paddle_cpu_layout_holdout50.get("gpu", [{}]) or [{}]
                        )[0].get("peak_memory_delta_mib")
                        or 0
                    ),
                    "gpu_peak_utilization": int(
                        (
                            paddle_cpu_layout_holdout50.get("gpu", [{}]) or [{}]
                        )[0].get("peak_utilization_percent")
                        or 0
                    ),
                    "replacement_characters": int(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "unicode_replacement_characters"
                        )
                        or 0
                    ),
                    "validation": dict(
                        paddle_cpu_layout_holdout50.get("quality", {}).get(
                            "validation"
                        )
                        or {}
                    ),
                    "score_eligible": False,
                    "holdout": False,
                    "official_holdout_unchanged": True,
                    "claim_boundary": str(
                        paddle_cpu_layout_holdout50.get("claim_boundary") or ""
                    ),
                    "report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-table-repair-20260806.json",
                },
                "claim_boundary": str(
                    resilient_local_pdf.get("claim_boundary") or ""
                ),
            },
            "xfund_scan_matrix": {
                "status": str(xfund_scan_matrix.get("status") or "NOT_RUN"),
                "pages": int(xfund_scan_matrix.get("pages") or 0),
                "languages": xfund_scan_matrix.get("languages", []),
                "holdout": bool(xfund_scan_matrix.get("holdout")),
                "full_richtext_score_eligible": bool(
                    xfund_scan_matrix.get("full_richtext_score_eligible")
                ),
                "baseline": {
                    "strict_span_recall": float(
                        xfund_scan_results.get(
                            "xfund-dev20-paddleocr-vl-3.7", {}
                        )
                        .get("overall", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "fuzzy_90_span_recall": float(
                        xfund_scan_results.get(
                            "xfund-dev20-paddleocr-vl-3.7", {}
                        )
                        .get("overall", {})
                        .get("fuzzy_90_span_recall")
                        or 0
                    ),
                },
                "v12": {
                    "strict_span_recall": float(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.2", {}
                        )
                        .get("overall", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                },
                "v13": {
                    "strict_span_recall": float(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.3-scan-aware", {}
                        )
                        .get("overall", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "fuzzy_90_span_recall": float(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.3-scan-aware", {}
                        )
                        .get("overall", {})
                        .get("fuzzy_90_span_recall")
                        or 0
                    ),
                    "seconds": float(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.3-scan-aware", {}
                        ).get("end_to_end_seconds")
                        or 0
                    ),
                    "represented_pages": int(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.3-scan-aware", {}
                        ).get("represented_pages")
                        or 0
                    ),
                    "replacement_characters": int(
                        xfund_scan_results.get(
                            "xfund-dev20-resilient-v1.3-scan-aware", {}
                        ).get("replacement_characters")
                        or 0
                    ),
                },
                "report": "benchmarks/reports/xfund-v1.0-multilingual-forms-method-matrix-v2-20260804.json",
                "claim_boundary": str(
                    xfund_scan_matrix.get("claim_boundary") or ""
                ),
            },
            "mixed_page_fusion": {
                "status": str(mixed_scan_matrix.get("status") or "NOT_RUN"),
                "pages": int(mixed_scan_matrix.get("pages") or 0),
                "native_pages": int(mixed_scan_matrix.get("native_pages") or 0),
                "scan_pages": int(mixed_scan_matrix.get("scan_pages") or 0),
                "holdout": bool(mixed_scan_matrix.get("holdout")),
                "full_richtext_score_eligible": bool(
                    mixed_scan_matrix.get("full_richtext_score_eligible")
                ),
                "v13": {
                    "scan_strict": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.3", {}
                        )
                        .get("scan_text", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "native_strict": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.3", {}
                        )
                        .get("native_text_coverage", {})
                        .get("strict_anchor_recall")
                        or 0
                    ),
                    "represented_pages": int(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.3", {}
                        ).get("represented_pages")
                        or 0
                    ),
                },
                "v14": {
                    "scan_strict": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        )
                        .get("scan_text", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "scan_fuzzy_90": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        )
                        .get("scan_text", {})
                        .get("fuzzy_90_span_recall")
                        or 0
                    ),
                    "native_strict": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        )
                        .get("native_text_coverage", {})
                        .get("strict_anchor_recall")
                        or 0
                    ),
                    "represented_pages": int(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        ).get("represented_pages")
                        or 0
                    ),
                    "seconds": float(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        ).get("end_to_end_seconds")
                        or 0
                    ),
                    "replacement_characters": int(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        ).get("replacement_characters")
                        or 0
                    ),
                    "exact_page_classification": bool(
                        mixed_scan_results.get(
                            "mixed-dev20-resilient-v1.4-page-fusion-final", {}
                        )
                        .get("routing", {})
                        .get("exact_page_classification")
                    ),
                },
                "report": "benchmarks/reports/mixed-native-scan-method-matrix-v2-20260804.json",
                "claim_boundary": str(
                    mixed_scan_matrix.get("claim_boundary") or ""
                ),
            },
            "ocr_second_engine": {
                "status": str(
                    ocr_candidate_comparison.get("status") or "NOT_RUN"
                ),
                "spans": int(
                    ocr_candidate_comparison.get("overall", {}).get("spans") or 0
                ),
                "paddle_strict": float(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "paddle_strict_recall"
                    )
                    or 0
                ),
                "glm_strict": float(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "glm_strict_recall"
                    )
                    or 0
                ),
                "glm_fuzzy_90": float(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "glm_fuzzy_90_recall"
                    )
                    or 0
                ),
                "oracle_union": float(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "strict_oracle_union_recall"
                    )
                    or 0
                ),
                "paddle_only": int(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "paddle_only_strict"
                    )
                    or 0
                ),
                "glm_only": int(
                    ocr_candidate_comparison.get("overall", {}).get(
                        "glm_only_strict"
                    )
                    or 0
                ),
                "glm_extrapolated_seconds_100p": float(
                    ocr_candidate_comparison.get("glm_runtime", {}).get(
                        "extrapolated_total_seconds_per_100_pages"
                    )
                    or 0
                ),
                "glm_within_budget": bool(
                    ocr_candidate_comparison.get("glm_runtime", {}).get(
                        "within_1800_second_budget_by_linear_extrapolation"
                    )
                ),
                "glm_peak_vram_bytes": int(
                    ocr_candidate_comparison.get("glm_runtime", {}).get(
                        "peak_vram_bytes"
                    )
                    or 0
                ),
                "fusion_profiles": [
                    {
                        "name": str(item.get("name") or ""),
                        "strict": float(item.get("strict_recall") or 0),
                        "fuzzy_90": float(item.get("fuzzy_90_recall") or 0),
                        "appended_lines": int(
                            item.get("supplement_totals", {}).get(
                                "appended_lines"
                            )
                            or 0
                        ),
                    }
                    for item in ocr_line_fusion.get("profiles", [])
                    if isinstance(item, dict)
                ],
                "checkbox_strict": float(
                    next(
                        (
                            item.get("strict_recall")
                            for item in ocr_error_analysis.get("groups", [])
                            if item.get("group") == "feature:contains_checkbox"
                        ),
                        0,
                    )
                    or 0
                ),
                "promoted": False,
                "holdout": False,
                "report": "benchmarks/reports/xfund-dev20-paddle-glm-ocr-candidates-v1-20260804.json",
                "claim_boundary": str(
                    ocr_candidate_comparison.get("claim_boundary") or ""
                ),
            },
            "budgeted_ocr_specialist": {
                "status": str(
                    budgeted_ocr_experiment.get("status") or "NOT_RUN"
                ),
                "pages": int(budgeted_ocr_evaluation.get("budget", {}).get("page_count") or 0),
                "selected_pages": budgeted_ocr_evaluation.get("selected_pages", []),
                "selected_count": len(
                    budgeted_ocr_evaluation.get("selected_pages", [])
                ),
                "paddle_strict": float(
                    (
                        budgeted_ocr_baseline.get("results", [{}]) or [{}]
                    )[0]
                    .get("overall", {})
                    .get("strict_span_recall")
                    or 0
                ),
                "candidate_strict": float(
                    budgeted_ocr_evaluation.get("strict_recall") or 0
                ),
                "candidate_fuzzy_90": float(
                    budgeted_ocr_evaluation.get("fuzzy_90_recall") or 0
                ),
                "all_pages_present": bool(
                    budgeted_ocr_evaluation.get("all_pages_present")
                ),
                "output_ready_seconds_20p": float(
                    budgeted_ocr_experiment.get("output_ready_seconds") or 0
                ),
                "actual_extrapolated_seconds_100p": float(
                    budgeted_ocr_experiment.get(
                        "extrapolated_output_ready_seconds_per_100_pages"
                    )
                    or 0
                ),
                "conservative_seconds_100p": float(
                    budgeted_ocr_evaluation.get("budget", {}).get(
                        "extrapolated_conservative_seconds_per_100_pages"
                    )
                    or 0
                ),
                "conservative_within_budget": bool(
                    budgeted_ocr_evaluation.get("budget", {}).get(
                        "conservative_within_scaled_budget"
                    )
                ),
                "richtext_blocks": int(budgeted_ocr_richtext.get("blocks") or 0),
                "supplement_blocks": int(
                    budgeted_ocr_richtext.get("supplement_blocks") or 0
                ),
                "supplement_lines": int(
                    budgeted_ocr_richtext.get("supplement_lines") or 0
                ),
                "copy_status": str(budgeted_ocr_copy.get("status") or "NOT_RUN"),
                "copy_browsers": [
                    str(item.get("browser") or "")
                    for item in budgeted_ocr_copy.get("browsers", [])
                    if isinstance(item, dict)
                ],
                "replacement_characters": int(
                    budgeted_ocr_richtext.get("replacement_characters") or 0
                ),
                "promoted": False,
                "holdout": False,
                "report": "benchmarks/reports/xfund-dev20-integrated-budgeted-ocr-specialist-v1-20260804.json",
                "claim_boundary": str(
                    budgeted_ocr_experiment.get("claim_boundary") or ""
                ),
            },
            "olmocr_holdout_round1": {
                "status": str(
                    olmocr_holdout_round1_seal.get("status") or "NOT_RUN"
                ),
                "pages": int(
                    olmocr_holdout_round1.get("summary", {}).get(
                        "expected_pages"
                    )
                    or 0
                ),
                "tests": int(
                    olmocr_holdout_round1.get("summary", {}).get("total_tests")
                    or 0
                ),
                "passed": int(
                    olmocr_holdout_round1.get("summary", {}).get("passed") or 0
                ),
                "score": float(
                    olmocr_holdout_round1.get("summary", {}).get("score") or 0
                ),
                "by_type": {
                    str(name): float(item.get("score") or 0)
                    for name, item in olmocr_holdout_round1.get(
                        "summary", {}
                    ).get("by_test_type", {}).items()
                    if isinstance(item, dict)
                },
                "missing_pages": int(
                    olmocr_holdout_round1.get("summary", {}).get(
                        "missing_page_count"
                    )
                    or 0
                ),
                "invalid_utf8_pages": int(
                    olmocr_holdout_round1.get("summary", {}).get(
                        "invalid_utf8_page_count"
                    )
                    or 0
                ),
                "evaluation_errors": int(
                    olmocr_holdout_round1.get("summary", {}).get(
                        "evaluation_error_count"
                    )
                    or 0
                ),
                "elapsed_seconds": float(
                    olmocr_holdout_round1_experiment.get("elapsed_seconds") or 0
                ),
                "needs_review": sum(
                    1
                    for item in olmocr_holdout_round1_experiment.get(
                        "records", []
                    )
                    if isinstance(item, dict)
                    and item.get("status") == "NEEDS_REVIEW"
                ),
                "route_counts": {
                    name: sum(
                        1
                        for item in olmocr_holdout_round1_seal.get("routes", [])
                        if isinstance(item, dict) and item.get("selected") == name
                    )
                    for name in ("opendataloader-pdf", "paddleocr-vl")
                },
                "risk_page_counts": {
                    name: sum(
                        bool(page.get("risks", {}).get(name))
                        for document in olmocr_holdout_round1_risk.get(
                            "documents", []
                        )
                        if isinstance(document, dict)
                        for page in document.get("pages", [])
                        if isinstance(page, dict)
                    )
                    for name in (
                        "scan_or_missing_text_layer",
                        "tiny_text",
                        "table_structure",
                        "multi_column_order",
                        "formula_structure",
                        "hidden_or_nonvisible_text",
                        "text_extractor_disagreement",
                        "dense_tiny_raster",
                    )
                },
                "extractor_disagreement_categories": [
                    str(document.get("category") or "")
                    for document in olmocr_holdout_round1_risk.get(
                        "documents", []
                    )
                    if isinstance(document, dict)
                    and any(
                        bool(
                            page.get("risks", {}).get(
                                "text_extractor_disagreement"
                            )
                        )
                        for page in document.get("pages", [])
                        if isinstance(page, dict)
                    )
                ],
                "sealed": bool(
                    olmocr_holdout_round1_seal.get("status")
                    == "SEALED_FAILED_ACCEPTANCE"
                ),
                "acceptance_passed": bool(
                    olmocr_holdout_round1_seal.get("acceptance", {}).get(
                        "passed"
                    )
                ),
                "promoted": False,
                "next_unseen_holdout": "无：OmniDocBench 50页已于2026-08-05一次性开启",
                "report": "benchmarks/reports/olmocr-holdout-round1-resilient-v1.4-page-fusion-20260804.json",
                "claim_boundary": str(
                    olmocr_holdout_round1_seal.get("claim_boundary") or ""
                ),
            },
            "omnidocbench_holdout_round1": {
                "status": str(
                    omnidoc_holdout_result.get("status") or "NOT_RUN"
                ),
                "round_id": str(
                    omnidoc_holdout_result.get("round_id") or ""
                ),
                "pages": int(omnidoc_holdout_result.get("page_count") or 0),
                "candidate_count": len(
                    omnidoc_holdout_freeze.get("candidates", [])
                ),
                "frozen_file_count": len(
                    omnidoc_holdout_freeze.get("frozen_files", [])
                ),
                "predictions_sealed_before_gold": bool(
                    omnidoc_holdout_predictions.get("status")
                    == "PREDICTIONS_SEALED_GOLD_UNOPENED"
                ),
                "opened_once": bool(
                    omnidoc_holdout_result.get("opened_once")
                ),
                "same_round_tuning_allowed": bool(
                    omnidoc_holdout_result.get(
                        "same_round_tuning_allowed"
                    )
                ),
                "methods": omnidoc_holdout_methods,
                "leader": (
                    max(
                        omnidoc_holdout_methods,
                        key=lambda method: method["overall"],
                    )["id"]
                    if omnidoc_holdout_methods
                    else ""
                ),
                "promoted": False,
                "promotion_blocked_until_human_gold": bool(
                    omnidoc_holdout_result.get(
                        "promotion_blocked_until_human_gold", True
                    )
                ),
                "post_holdout_protocol_fix": {
                    "status": str(
                        mineru_image_protocol_guard.get("status") or "NOT_RUN"
                    ),
                    "policy": str(
                        mineru_image_protocol_guard.get("policy") or ""
                    ),
                    "full_content_preserved": bool(
                        mineru_image_protocol_guard.get("behavior", {}).get(
                            "full_provider_content_preserved"
                        )
                    ),
                    "block_scoped": bool(
                        mineru_image_protocol_guard.get("behavior", {}).get(
                            "overflow_is_block_scoped"
                        )
                    ),
                    "tests_passed": int(
                        mineru_image_protocol_guard.get("verification", {}).get(
                            "full_test_suite_passed"
                        )
                        or 0
                    ),
                    "tests_failed": int(
                        mineru_image_protocol_guard.get("verification", {}).get(
                            "full_test_suite_failed"
                        )
                        or 0
                    ),
                    "development_replay": {
                        "status": str(
                            mineru_image_protocol_replay.get("status") or "NOT_RUN"
                        ),
                        "documents_passed": int(
                            mineru_image_protocol_replay.get("documents_passed") or 0
                        ),
                        "documents_failed": int(
                            mineru_image_protocol_replay.get("documents_failed") or 0
                        ),
                        "blocks": int(
                            mineru_image_protocol_replay.get("blocks") or 0
                        ),
                        "images": int(
                            mineru_image_protocol_replay.get("images") or 0
                        ),
                        "guarded_images": int(
                            mineru_image_protocol_replay.get("guarded_images") or 0
                        ),
                        "elapsed_seconds": float(
                            mineru_image_protocol_replay.get("elapsed_seconds") or 0
                        ),
                        "gold_loaded": bool(
                            mineru_image_protocol_replay.get("gold_loaded")
                        ),
                        "frozen_holdout_used": bool(
                            mineru_image_protocol_replay.get("frozen_holdout_used")
                        ),
                    },
                    "holdout_rescored": bool(
                        mineru_image_protocol_guard.get("holdout_round1_rescored")
                    ),
                    "promotion_eligible": bool(
                        mineru_image_protocol_guard.get("promotion_eligible")
                    ),
                    "report": (
                        "benchmarks/reports/"
                        "mineru-image-overflow-protocol-guard-v1-20260805.json"
                    ),
                    "claim_boundary": str(
                        mineru_image_protocol_guard.get("claim_boundary") or ""
                    ),
                },
                "report": (
                    "benchmarks/holdout/omnidocbench-round1-20260805/"
                    "official-score/round-result.json"
                ),
                "claim_boundary": str(
                    omnidoc_holdout_result.get("claim_boundary") or ""
                ),
            },
            "olmocr_risk_routing_diagnostic": {
                "status": str(
                    olmocr_risk_routing_diagnostic.get("status") or "NOT_RUN"
                ),
                "profiles": [
                    {
                        "name": str(item.get("name") or ""),
                        "passed": int(item.get("passed") or 0),
                        "tests": int(item.get("tests") or 0),
                        "score": float(item.get("score") or 0),
                        "seconds_7p": float(item.get("seconds_7p") or 0),
                        "linear_seconds_100p": float(
                            item.get("linear_seconds_100p") or 0
                        ),
                    }
                    for item in olmocr_risk_routing_diagnostic.get(
                        "profiles", []
                    )
                    if isinstance(item, dict)
                ],
                "best_score": float(
                    olmocr_risk_routing_diagnostic.get(
                        "best_diagnostic", {}
                    ).get("score")
                    or 0
                ),
                "best_passed": int(
                    olmocr_risk_routing_diagnostic.get(
                        "best_diagnostic", {}
                    ).get("passed")
                    or 0
                ),
                "tests": int(
                    olmocr_risk_routing_diagnostic.get(
                        "best_diagnostic", {}
                    ).get("tests")
                    or 0
                ),
                "linear_seconds_100p": float(
                    olmocr_risk_routing_diagnostic.get(
                        "time_budget", {}
                    ).get("linear_seconds_100p")
                    or 0
                ),
                "linear_within_budget": bool(
                    olmocr_risk_routing_diagnostic.get(
                        "time_budget", {}
                    ).get("linear_within_budget")
                ),
                "actual_100_page_run": bool(
                    olmocr_risk_routing_diagnostic.get(
                        "time_budget", {}
                    ).get("actual_100_page_run")
                ),
                "dense_dev_pages": int(
                    olmocr_risk_routing_diagnostic.get(
                        "dense_tiny_raster_policy", {}
                    ).get("dev_selected_count")
                    or 0
                ),
                "dense_diagnostic_pages": int(
                    olmocr_risk_routing_diagnostic.get(
                        "dense_tiny_raster_policy", {}
                    ).get("opened_diagnostic_selected_count")
                    or 0
                ),
                "glm_dpi": int(
                    olmocr_risk_routing_diagnostic.get("glm450", {}).get(
                        "dpi"
                    )
                    or 0
                ),
                "glm_seconds": float(
                    olmocr_risk_routing_diagnostic.get("glm450", {}).get(
                        "seconds"
                    )
                    or 0
                ),
                "glm_peak_vram_bytes": int(
                    olmocr_risk_routing_diagnostic.get("glm450", {}).get(
                        "peak_vram_bytes"
                    )
                    or 0
                ),
                "all_dense_100p_cap": int(
                    dense_tiny_glm_budget.get(
                        "synthetic_all_dense_100p", {}
                    ).get("capacity")
                    or 0
                ),
                "all_dense_100p_conservative_seconds": float(
                    dense_tiny_glm_budget.get(
                        "synthetic_all_dense_100p", {}
                    ).get("budget", {}).get("conservative_seconds")
                    or 0
                ),
                "all_dense_100p_within_budget": bool(
                    dense_tiny_glm_budget.get(
                        "synthetic_all_dense_100p", {}
                    ).get("budget", {}).get("within_budget")
                ),
                "remaining_failures": olmocr_risk_routing_diagnostic.get(
                    "remaining_failures", {}
                ),
                "promotion_eligible": bool(
                    olmocr_risk_routing_diagnostic.get("promotion_eligible")
                ),
                "report": "benchmarks/reports/olmocr-opened-round1-risk-routing-diagnostic-v1-20260804.json",
                "claim_boundary": str(
                    olmocr_risk_routing_diagnostic.get("claim_boundary") or ""
                ),
            },
            "resilient_v15_actual100": {
                "status": str(resilient_v15_actual100.get("status") or "NOT_RUN"),
                "pages": int(resilient_v15_actual100.get("page_count") or 0),
                "represented_pages": int(
                    resilient_v15_actual100.get("represented_pages") or 0
                ),
                "blocks": int(resilient_v15_actual100.get("blocks") or 0),
                "block_types": resilient_v15_actual100.get("block_types", {}),
                "elapsed_seconds": float(
                    resilient_v15_actual100.get("elapsed_seconds") or 0
                ),
                "hard_budget_seconds": float(
                    resilient_v15_actual100.get("hard_budget_seconds") or 0
                ),
                "within_time_budget": bool(
                    resilient_v15_actual100.get("within_time_budget")
                ),
                "risk_pages": int(
                    resilient_v15_actual100.get("route", {}).get(
                        "risk_page_count"
                    )
                    or 0
                ),
                "risk_counts": resilient_v15_actual100.get("route", {}).get(
                    "risk_counts", {}
                ),
                "validation": resilient_v15_actual100.get("validation", {}).get(
                    "summary", {}
                ),
                "formula_detail": str(
                    resilient_v15_actual100.get("validation", {}).get(
                        "formula", {}
                    ).get("detail")
                    or ""
                ),
                "image_detail": str(
                    resilient_v15_actual100.get("validation", {}).get(
                        "images", {}
                    ).get("detail")
                    or ""
                ),
                "natural_language_detail": str(
                    resilient_v15_actual100.get("validation", {}).get(
                        "natural_language", {}
                    ).get("detail")
                    or ""
                ),
                "replacement_characters": int(
                    resilient_v15_actual100.get("replacement_characters") or 0
                ),
                "copy_status": str(
                    resilient_v15_actual100.get("copy", {}).get("status")
                    or "NOT_RUN"
                ),
                "copy_browsers": resilient_v15_actual100.get("copy", {}).get(
                    "browsers", []
                ),
                "copy_blocks": int(
                    resilient_v15_actual100.get("copy", {}).get("blocks") or 0
                ),
                "promoted": False,
                "holdout": False,
                "report": "benchmarks/reports/resilient-v1.5-actual100-formula-textbook-20260804.json",
                "claim_boundary": str(
                    resilient_v15_actual100.get("claim_boundary") or ""
                ),
            },
            "resilient_v16_docling_primary_actual100": {
                "status": str(
                    resilient_v16_formula_residual.get("status") or "NOT_RUN"
                ),
                "pages": int(
                    resilient_v16_formula_residual.get("summary", {}).get("pages")
                    or 0
                ),
                "represented_pages": int(
                    resilient_v16_actual100_resource.get("quality", {}).get(
                        "represented_pages"
                    )
                    or 0
                ),
                "blocks": int(
                    resilient_v16_actual100_resource.get("quality", {}).get("blocks")
                    or 0
                ),
                "facsimile_pages": int(
                    resilient_v16_actual100_resource.get("quality", {}).get(
                        "facsimile_pages"
                    )
                    or 0
                ),
                "baseline_seconds": float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "baseline_wall_seconds"
                    )
                    or 0
                ),
                "specialist_seconds": float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "specialist_model_load_seconds"
                    )
                    or 0
                )
                + float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "specialist_inference_seconds"
                    )
                    or 0
                ),
                "combined_seconds": float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "combined_observed_stage_seconds"
                    )
                    or 0
                ),
                "hard_budget_seconds": float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "hard_budget_seconds"
                    )
                    or 0
                ),
                "budget_margin_seconds": float(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "budget_margin_seconds"
                    )
                    or 0
                ),
                "within_time_budget": bool(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "within_budget_by_observed_stage_sum"
                    )
                ),
                "baseline_formula_count": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "baseline_formula_count"
                    )
                    or 0
                ),
                "baseline_formula_structural_failures": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "baseline_formula_structural_failures"
                    )
                    or 0
                ),
                "baseline_katex_failures": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "baseline_katex_failures"
                    )
                    or 0
                ),
                "unique_residual_failures": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "unique_residual_failures"
                    )
                    or 0
                ),
                "mapped_crops": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "mapped_crops"
                    )
                    or 0
                ),
                "unmapped_failures": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "unmapped_failures"
                    )
                    or 0
                ),
                "candidate_outputs": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "candidate_outputs"
                    )
                    or 0
                ),
                "candidate_structure_passed": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "candidate_structure_passed"
                    )
                    or 0
                ),
                "candidate_katex_valid": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "candidate_strict_katex_valid"
                    )
                    or 0
                ),
                "syntactic_repair_signals": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "syntactic_repair_signals"
                    )
                    or 0
                ),
                "similarity_ge_090": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "candidate_similarity_ge_0_90"
                    )
                    or 0
                ),
                "similarity_ge_075": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "candidate_similarity_ge_0_75"
                    )
                    or 0
                ),
                "undecodable_object_text": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "object_text_with_undecodable_glyph"
                    )
                    or 0
                ),
                "automatic_selected": int(
                    resilient_v16_formula_residual.get("summary", {}).get(
                        "automatic_selected"
                    )
                    or 0
                ),
                "validation": resilient_v16_actual100_resource.get("quality", {}).get(
                    "validation", {}
                ),
                "images": 22,
                "image_descriptions": 0,
                "tables": 0,
                "replacement_characters": int(
                    resilient_v16_actual100_resource.get("quality", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "ram_peak_delta_bytes": int(
                    resilient_v16_actual100_resource.get("memory", {}).get(
                        "peak_delta_bytes"
                    )
                    or 0
                ),
                "gpu_name": str(
                    resilient_v16_gpu.get("name") or ""
                ),
                "gpu_peak_delta_mib": int(
                    resilient_v16_gpu.get("peak_memory_delta_mib")
                    or 0
                ),
                "gpu_peak_utilization_percent": int(
                    resilient_v16_gpu.get("peak_utilization_percent")
                    or 0
                ),
                "gpu_peak_temperature_c": int(
                    resilient_v16_gpu.get("peak_temperature_c")
                    or 0
                ),
                "disk_final_bytes": int(
                    resilient_v16_actual100_resource.get("disk", {}).get(
                        "final_run_directory_bytes"
                    )
                    or 0
                ),
                "promoted": False,
                "holdout": False,
                "integrated_rerun": False,
                "report": "benchmarks/reports/resilient-v16-docling-primary-formula-residual-summary-20260805.json",
                "claim_boundary": str(
                    resilient_v16_formula_residual.get("claim_boundary") or ""
                ),
            },
            "resilient_v17_adaptive_mixed20": {
                "status": str(
                    resilient_v17_adaptive_mixed20.get("status") or "NOT_RUN"
                ),
                "pages": int(
                    resilient_v17_adaptive_mixed20.get("sample", {}).get("pages")
                    or 0
                ),
                "native_pages": int(
                    resilient_v17_adaptive_mixed20.get("sample", {}).get(
                        "native_pages"
                    )
                    or 0
                ),
                "scan_pages": int(
                    resilient_v17_adaptive_mixed20.get("sample", {}).get("scan_pages")
                    or 0
                ),
                "represented_pages": int(
                    resilient_v17_adaptive_mixed20.get("comparison", {})
                    .get("resilient_v17_docling_failure_closed_fusion", {})
                    .get("represented_pages")
                    or 0
                ),
                "elapsed_seconds": float(
                    resilient_v17_adaptive_mixed20.get("budget", {}).get(
                        "actual_20_page_seconds"
                    )
                    or 0
                ),
                "hard_seconds": float(
                    resilient_v17_adaptive_mixed20.get("budget", {}).get(
                        "hard_20_page_seconds"
                    )
                    or 0
                ),
                "within_budget": bool(
                    resilient_v17_adaptive_mixed20.get("budget", {}).get(
                        "actual_20_page_within_budget"
                    )
                ),
                "projection_100_seconds": float(
                    resilient_v17_adaptive_mixed20.get("budget", {}).get(
                        "linear_projection_100_page_seconds"
                    )
                    or 0
                ),
                "actual_100_page_run": bool(
                    resilient_v17_adaptive_mixed20.get("budget", {}).get(
                        "actual_100_page_run"
                    )
                ),
                "v14": resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                    "resilient_v14_paddle_page_fusion", {}
                ),
                "v17": resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                    "resilient_v17_docling_failure_closed_fusion", {}
                ),
                "delta_scan_strict_points": float(
                    resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                        "delta_scan_strict_percentage_points"
                    )
                    or 0
                ),
                "delta_scan_fuzzy_points": float(
                    resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                        "delta_scan_fuzzy_90_percentage_points"
                    )
                    or 0
                ),
                "delta_native_strict_points": float(
                    resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                        "delta_native_strict_percentage_points"
                    )
                    or 0
                ),
                "elapsed_multiplier": float(
                    resilient_v17_adaptive_mixed20.get("comparison", {}).get(
                        "elapsed_multiplier"
                    )
                    or 0
                ),
                "attempts": [
                    {
                        "id": str(item.get("id") or ""),
                        "status": str(item.get("status") or ""),
                    }
                    for item in resilient_v17_adaptive_mixed20.get("attempts", [])
                    if isinstance(item, dict)
                ],
                "failed_pages": len(
                    resilient_v17_adaptive_mixed20.get("attempts", [{}])[-1].get(
                        "docling_failed_pages", []
                    )
                )
                if resilient_v17_adaptive_mixed20.get("attempts")
                else 0,
                "blocks": int(
                    resilient_v17_adaptive_mixed20.get("attempts", [{}])[-1].get(
                        "blocks"
                    )
                    or 0
                )
                if resilient_v17_adaptive_mixed20.get("attempts")
                else 0,
                "validation": resilient_v17_adaptive_mixed20.get("attempts", [{}])[
                    -1
                ].get("validation", {})
                if resilient_v17_adaptive_mixed20.get("attempts")
                else {},
                "gold_used_at_runtime": bool(
                    resilient_v17_adaptive_mixed20.get("gold_used_at_runtime")
                ),
                "development_gold_used_for_evaluation": bool(
                    resilient_v17_adaptive_mixed20.get(
                        "development_gold_used_for_evaluation"
                    )
                ),
                "promoted": False,
                "report": "benchmarks/reports/resilient-v17-adaptive-mixed20-summary-20260805.json",
                "claim_boundary": str(
                    resilient_v17_adaptive_mixed20.get("claim_boundary") or ""
                ),
            },
            "xfund_holdout_progression": {
                "round1": {
                    "status": str(xfund_holdout_round1.get("status") or "NOT_RUN"),
                    "pages": int(
                        xfund_holdout_round1.get("result", {}).get("pages") or 0
                    ),
                    "represented_pages": int(
                        xfund_holdout_round1.get("result", {}).get(
                            "represented_pages"
                        )
                        or 0
                    ),
                    "strict_span_recall": float(
                        xfund_holdout_round1.get("result", {})
                        .get("overall", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "fuzzy_90_span_recall": float(
                        xfund_holdout_round1.get("result", {})
                        .get("overall", {})
                        .get("fuzzy_90_span_recall")
                        or 0
                    ),
                    "wall_seconds": float(
                        xfund_holdout_round1.get("result", {}).get(
                            "end_to_end_seconds"
                        )
                        or 0
                    ),
                    "rescoring_allowed": bool(
                        xfund_holdout_round1.get("rescoring_allowed")
                    ),
                    "route": "Docling primary; non-empty editable-character gate",
                },
                "round2": {
                    "status": str(xfund_holdout_round2.get("status") or "NOT_RUN"),
                    "pages": int(
                        xfund_holdout_round2.get("results", {})
                        .get("resilient-v18", {})
                        .get("pages")
                        or 0
                    ),
                    "represented_pages": int(
                        xfund_holdout_round2.get("results", {})
                        .get("resilient-v18", {})
                        .get("represented_pages")
                        or 0
                    ),
                    "strict_span_recall": float(
                        xfund_holdout_round2.get("results", {})
                        .get("resilient-v18", {})
                        .get("overall", {})
                        .get("strict_span_recall")
                        or 0
                    ),
                    "fuzzy_90_span_recall": float(
                        xfund_holdout_round2.get("results", {})
                        .get("resilient-v18", {})
                        .get("overall", {})
                        .get("fuzzy_90_span_recall")
                        or 0
                    ),
                    "wall_seconds": float(
                        xfund_holdout_round2.get("results", {})
                        .get("resilient-v18", {})
                        .get("wall_seconds")
                        or 0
                    ),
                    "reference_strict_span_recall": float(
                        xfund_holdout_round2.get("comparison", {}).get(
                            "reference_strict_span_recall"
                        )
                        or 0
                    ),
                    "delta_strict_percentage_points": float(
                        xfund_holdout_round2.get("comparison", {}).get(
                            "test_minus_reference_percentage_points"
                        )
                        or 0
                    ),
                    "absolute_gates_passed": bool(
                        xfund_holdout_round2.get("comparison", {}).get(
                            "test_absolute_gates_passed"
                        )
                    ),
                    "noninferiority_passed": bool(
                        xfund_holdout_round2.get("comparison", {}).get(
                            "noninferiority_passed"
                        )
                    ),
                    "rescoring_allowed": bool(
                        xfund_holdout_round2.get("rescoring_allowed")
                    ),
                    "route": "Paddle scan primary; Docling failure closure",
                },
                "acceptance_contract": xfund_holdout_round2.get(
                    "acceptance_contract", {}
                ),
                "full_richtext_score_eligible": bool(
                    xfund_holdout_round2.get("full_richtext_score_eligible")
                ),
                "automatic_full_framework_promotion": bool(
                    xfund_holdout_round2.get("automatic_full_framework_promotion")
                ),
                "report": "benchmarks/holdout/xfund-round2-20260805/official-score/matrix-round-result.json",
                "claim_boundary": str(
                    xfund_holdout_round2.get("claim_boundary") or ""
                ),
            },
            "resilient_v17_adaptive_actual100": {
                "status": str(
                    resilient_v17_adaptive_actual100.get("status") or "NOT_RUN"
                ),
                "pages": int(
                    resilient_v17_adaptive_actual100.get("completeness", {}).get(
                        "pages"
                    )
                    or 0
                ),
                "represented_pages": int(
                    resilient_v17_adaptive_actual100.get("completeness", {}).get(
                        "represented_pages"
                    )
                    or 0
                ),
                "facsimile_pages": int(
                    resilient_v17_adaptive_actual100.get("completeness", {}).get(
                        "facsimile_pages"
                    )
                    or 0
                ),
                "blocks": int(
                    resilient_v17_adaptive_actual100.get("completeness", {}).get(
                        "blocks"
                    )
                    or 0
                ),
                "wall_seconds": float(
                    resilient_v17_adaptive_actual100.get("runtime", {}).get(
                        "wall_seconds"
                    )
                    or 0
                ),
                "hard_seconds": float(
                    resilient_v17_adaptive_actual100.get("runtime", {}).get(
                        "hard_budget_seconds"
                    )
                    or 1800
                ),
                "within_budget": bool(
                    resilient_v17_adaptive_actual100.get("runtime", {}).get(
                        "within_budget"
                    )
                ),
                "speedup_over_v16": float(
                    resilient_v17_adaptive_actual100.get("runtime", {}).get(
                        "speedup_over_v16"
                    )
                    or 0
                ),
                "validation": resilient_v17_adaptive_actual100.get(
                    "completeness", {}
                ).get("validation", {}),
                "replacement_characters": int(
                    resilient_v17_adaptive_actual100.get("completeness", {}).get(
                        "replacement_characters"
                    )
                    or 0
                ),
                "risk_page_count": int(
                    resilient_v17_adaptive_actual100.get("routing", {}).get(
                        "risk_page_count"
                    )
                    or 0
                ),
                "page_fusion_count": int(
                    resilient_v17_adaptive_actual100.get("routing", {}).get(
                        "page_fusion_count"
                    )
                    or 0
                ),
                "unfused_pages": resilient_v17_adaptive_actual100.get(
                    "routing", {}
                ).get("unfused_pages", []),
                "formula_structural_failures": int(
                    resilient_v17_adaptive_actual100.get("quality_probes", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "katex_failures": int(
                    resilient_v17_adaptive_actual100.get("quality_probes", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "image_count": int(
                    resilient_v17_adaptive_actual100.get("quality_probes", {}).get(
                        "images"
                    )
                    or 0
                ),
                "image_description_coverage": float(
                    resilient_v17_adaptive_actual100.get("quality_probes", {}).get(
                        "image_description_coverage"
                    )
                    or 0
                ),
                "v16_native_mean_recall": float(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    )
                    .get("v16_native_text_coverage", {})
                    .get("mean_native_token_recall")
                    or 0
                ),
                "v17_native_mean_recall": float(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    )
                    .get("v17_native_text_coverage", {})
                    .get("mean_native_token_recall")
                    or 0
                ),
                "v17_native_minimum_recall": float(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    )
                    .get("v17_native_text_coverage", {})
                    .get("minimum_native_token_recall")
                    or 0
                ),
                "v17_native_minimum_page": int(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    )
                    .get("v17_native_text_coverage", {})
                    .get("minimum_page")
                    or 0
                ),
                "v16_formula_structural_failures": int(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    ).get("v16_formula_structural_failures")
                    or 0
                ),
                "v16_katex_failures": int(
                    resilient_v17_adaptive_actual100.get(
                        "baseline_comparison", {}
                    ).get("v16_katex_failures")
                    or 0
                ),
                "residual_formula_regions": resilient_v17_adaptive_actual100.get(
                    "residual_formula_regions", {}
                ),
                "promoted": bool(resilient_v17_adaptive_actual100.get("promoted")),
                "holdout_used": bool(
                    resilient_v17_adaptive_actual100.get("holdout_used")
                ),
                "report": "benchmarks/reports/resilient-v17-adaptive-actual100-summary-20260805.json",
                "claim_boundary": str(
                    resilient_v17_adaptive_actual100.get("claim_boundary") or ""
                ),
            },
            "resilient_v17_formula_residuals": {
                "status": str(
                    resilient_v17_formula_residuals.get("status") or "NOT_RUN"
                ),
                "inline_repairs": int(
                    resilient_v17_formula_residuals.get(
                        "deterministic_repair", {}
                    ).get("selected_inline_boundary_repairs")
                    or 0
                ),
                "baseline_structural_failures": int(
                    resilient_v17_formula_residuals.get(
                        "deterministic_repair", {}
                    ).get("baseline_formula_structural_failures")
                    or 0
                ),
                "repaired_structural_failures": int(
                    resilient_v17_formula_residuals.get(
                        "deterministic_repair", {}
                    ).get("repaired_formula_structural_failures")
                    or 0
                ),
                "baseline_katex_failures": int(
                    resilient_v17_formula_residuals.get(
                        "deterministic_repair", {}
                    ).get("baseline_katex_failures")
                    or 0
                ),
                "repaired_katex_failures": int(
                    resilient_v17_formula_residuals.get(
                        "deterministic_repair", {}
                    ).get("repaired_katex_failures")
                    or 0
                ),
                "initial_residuals": int(
                    resilient_v17_formula_residuals.get("residuals", {}).get(
                        "initial_unique"
                    )
                    or 0
                ),
                "remaining_residuals": int(
                    resilient_v17_formula_residuals.get("residuals", {}).get(
                        "after_deterministic_unique"
                    )
                    or 0
                ),
                "remaining_paragraph": int(
                    resilient_v17_formula_residuals.get("residuals", {}).get(
                        "remaining_paragraph_boundary_candidates"
                    )
                    or 0
                ),
                "remaining_display": int(
                    resilient_v17_formula_residuals.get("residuals", {}).get(
                        "remaining_display_formula_candidates"
                    )
                    or 0
                ),
                "specialist_backend": str(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "backend"
                    )
                    or ""
                ),
                "specialist_expected": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "expected"
                    )
                    or 0
                ),
                "specialist_completed": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "completed"
                    )
                    or 0
                ),
                "candidate_structure_passed": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "candidate_structure_passed"
                    )
                    or 0
                ),
                "candidate_katex_valid": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "candidate_strict_katex_valid"
                    )
                    or 0
                ),
                "candidate_similarity_ge_090": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "candidate_similarity_ge_0_90"
                    )
                    or 0
                ),
                "candidate_similarity_ge_075": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "candidate_similarity_ge_0_75"
                    )
                    or 0
                ),
                "automatic_selected": int(
                    resilient_v17_formula_residuals.get("specialist", {}).get(
                        "automatic_selected"
                    )
                    or 0
                ),
                "specialist_seconds": float(
                    resilient_v17_formula_residuals.get("budget", {}).get(
                        "specialist_observed_seconds"
                    )
                    or 0
                ),
                "baseline_plus_specialist_seconds": float(
                    resilient_v17_formula_residuals.get("budget", {}).get(
                        "baseline_plus_specialist_seconds"
                    )
                    or 0
                ),
                "repair_export_profiled": bool(
                    resilient_v17_formula_residuals.get("budget", {}).get(
                        "repair_export_profiled"
                    )
                ),
                "report": "benchmarks/reports/resilient-v17-adaptive-actual100-formula-residual-summary-20260805.json",
                "claim_boundary": str(
                    resilient_v17_formula_residuals.get("claim_boundary") or ""
                ),
            },
            "composite_multidomain_dev100": {
                "status": str(composite_multidomain_profile.get("status") or "NOT_RUN"),
                "pages": int(
                    composite_multidomain_profile.get("quality", {}).get("pages") or 0
                ),
                "represented_pages": int(
                    composite_multidomain_profile.get("quality", {}).get(
                        "represented_pages"
                    )
                    or 0
                ),
                "blocks": int(
                    composite_multidomain_profile.get("quality", {}).get("blocks") or 0
                ),
                "elapsed_seconds": float(
                    composite_multidomain_profile.get("runtime", {}).get("wall_seconds")
                    or 0
                ),
                "hard_budget_seconds": float(
                    composite_multidomain_profile.get("runtime", {}).get(
                        "timeout_seconds"
                    )
                    or 0
                ),
                "within_time_budget": bool(
                    composite_multidomain_profile.get("runtime", {}).get(
                        "within_1800_seconds"
                    )
                ),
                "validation": composite_multidomain_validation.get("summary", {}),
                "formula_structural_failures": int(
                    composite_multidomain_profile.get("quality", {}).get(
                        "formula_structural_failures"
                    )
                    or 0
                ),
                "katex_failures": int(
                    composite_multidomain_profile.get("quality", {}).get(
                        "katex_failures"
                    )
                    or 0
                ),
                "replacement_characters": 0,
                "undecodable_glyph_markers": 3,
                "formula_residual_jobs": int(
                    composite_multidomain_residual.get("summary", {})
                    .get("roles", {})
                    .get("residual-formula")
                    or 0
                ),
                "formula_candidate_completed": int(
                    composite_consensus_experts.get("paddleocr_vl_1_6", {}).get(
                        "outputs"
                    )
                    or 0
                ),
                "formula_candidate_structure_passed": int(
                    composite_consensus_experts.get("paddleocr_vl_1_6", {}).get(
                        "structure_passed"
                    )
                    or 0
                ),
                "formula_candidate_structure_failed": int(
                    max(
                        0,
                        int(composite_consensus_experts.get("paddleocr_vl_1_6", {}).get("outputs") or 0)
                        - int(composite_consensus_experts.get("paddleocr_vl_1_6", {}).get("structure_passed") or 0),
                    )
                ),
                "formula_candidate_overscoped": int(
                    composite_formula_candidates.get("summary", {}).get(
                        "overscoped_candidates"
                    )
                    or 0
                ),
                "formula_candidate_blank_inference": int(
                    composite_formula_candidates.get("summary", {}).get(
                        "blank_answer_inferences"
                    )
                    or 0
                ),
                "formula_candidate_boundary_leaks": int(
                    composite_formula_candidates.get("summary", {}).get(
                        "inline_boundary_context_leaks"
                    )
                    or 0
                ),
                "formula_candidate_automatic_selected": int(
                    composite_consensus_summary.get("automatic_selected")
                    or 0
                ),
                "deterministic_formula_candidates": int(
                    composite_deterministic_repairs.get("summary", {}).get(
                        "deterministic_candidates"
                    )
                    or 0
                ),
                "deterministic_formula_katex_valid": int(
                    composite_deterministic_repairs.get("summary", {}).get(
                        "strict_katex_valid"
                    )
                    or 0
                ),
                "formula_interval_false_positives_removed": 1,
                "formula_experts": composite_consensus_experts,
                "formula_two_expert_near_consensus": int(
                    composite_consensus_summary.get(
                        "jobs_with_any_two_expert_near_consensus"
                    )
                    or 0
                ),
                "formula_three_pair_near_consensus": int(
                    composite_consensus_summary.get(
                        "jobs_with_three_pair_near_consensus"
                    )
                    or 0
                ),
                "formula_without_near_consensus": int(
                    composite_consensus_summary.get("jobs_without_near_consensus")
                    or 0
                ),
                "formula_multi_expert_automatic_selected": int(
                    composite_consensus_summary.get("automatic_selected") or 0
                ),
                "formula_specialist_seconds": float(
                    composite_consensus_summary.get(
                        "specialist_seconds_including_model_load"
                    )
                    or 0
                ),
                "formula_baseline_plus_specialists_seconds": float(
                    composite_consensus_summary.get("baseline_plus_specialists_seconds")
                    or 0
                ),
                "formula_multi_expert_within_budget": bool(
                    composite_consensus_summary.get("within_100_page_budget")
                ),
                "residual_selected_jobs": int(
                    composite_multidomain_residual.get("summary", {}).get(
                        "selected_jobs"
                    )
                    or 0
                ),
                "residual_deferred_jobs": int(
                    composite_multidomain_residual.get("summary", {}).get(
                        "deferred_jobs"
                    )
                    or 0
                ),
                "residual_unresolved_jobs": int(
                    composite_multidomain_residual.get("summary", {}).get(
                        "unresolved_jobs"
                    )
                    or 0
                ),
                "residual_equivalent_pages": float(
                    composite_multidomain_residual.get("summary", {}).get(
                        "equivalent_full_page_area"
                    )
                    or 0
                ),
                "ram_peak_delta_bytes": int(
                    composite_multidomain_profile.get("memory", {}).get(
                        "peak_delta_bytes"
                    )
                    or 0
                ),
                "gpu_peak_delta_mib": int(
                    composite_gpu.get("peak_memory_delta_mib")
                    or 0
                ),
                "gpu_peak_utilization_percent": int(
                    composite_gpu.get("peak_utilization_percent")
                    or 0
                ),
                "holdout": False,
                "promoted": False,
                "report": "benchmarks/reports/composite-multidomain-dev100-v15-resource-profile-rerun2-20260804.json",
                "claim_boundary": (
                    "Gold-free multi-domain development diagnostic. Time and integrity gates pass, "
                    "but formula candidates require specialist or human adjudication; not promoted."
                ),
            },
            "platform_compatibility": {
                "status": str(platform_compatibility.get("status") or "NOT_RUN"),
                "windows_core": str(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("core_preflight")
                    or "NOT_RUN"
                ),
                "windows_required_passed": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("core_required_gates", {})
                    .get("required_passed")
                    or 0
                ),
                "windows_required_total": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("core_required_gates", {})
                    .get("required_total")
                    or 0
                ),
                "windows_actual100_seconds": float(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("real_100_page_conversion", {})
                    .get("wall_seconds")
                    or 0
                ),
                "windows_odl_actual100_status": str(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("portable_cpu_100_page_conversion", {})
                    .get("status")
                    or "NOT_RUN"
                ),
                "windows_odl_actual100_seconds": float(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("portable_cpu_100_page_conversion", {})
                    .get("wall_seconds")
                    or 0
                ),
                "windows_copy_engines": platform_compatibility.get("platforms", {})
                .get("windows", {})
                .get("segmented_copy", {})
                .get("engines", []),
                "copy_input_sha256": str(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("input_sha256")
                    or ""
                ),
                "copy_input_path_contains_oracle_marker": bool(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("input_path_contains_oracle_marker")
                ),
                "copy_blocks": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("blocks")
                    or 0
                ),
                "copy_formula_blocks": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("formula_blocks")
                    or 0
                ),
                "copy_rendered_katex": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("rendered_katex")
                    or 0
                ),
                "copy_formula_visual_fallbacks": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("formula_visual_fallbacks")
                    or 0
                ),
                "copy_review_only_blocks": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("review_only_copy_blocks")
                    or 0
                ),
                "copy_replacement_characters": int(
                    platform_compatibility.get("platforms", {})
                    .get("windows", {})
                    .get("segmented_copy", {})
                    .get("replacement_characters")
                    or 0
                ),
                "linux_core": str(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("core_preflight")
                    or "NOT_RUN"
                ),
                "linux_required_passed": int(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("core_required_gates", {})
                    .get("required_passed")
                    or 0
                ),
                "linux_required_total": int(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("core_required_gates", {})
                    .get("required_total")
                    or 0
                ),
                "linux_actual100_status": str(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("status")
                    or "NOT_RUN"
                ),
                "linux_actual100_seconds": float(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("wall_seconds")
                    or 0
                ),
                "linux_actual100_quality_passed": bool(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("quality_passed")
                ),
                "linux_actual100_route": str(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("route")
                    or "NOT_RUN"
                ),
                "linux_actual100_images": int(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("extracted_images")
                    or 0
                ),
                "linux_actual100_image_descriptions": int(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("image_descriptions")
                    or 0
                ),
                "linux_actual100_raw_glyph_sentinels": int(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("raw_undecodable_glyph_sentinels")
                    or 0
                ),
                "opendataloader_cross_platform_equivalent": bool(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("real_100_page_conversion", {})
                    .get("windows_linux_output_equivalent")
                ),
                "linux_native_fallback_seconds": float(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("deterministic_native_fallback_100_page_conversion", {})
                    .get("wall_seconds")
                    or 0
                ),
                "linux_copy_engines": platform_compatibility.get("platforms", {})
                .get("linux", {})
                .get("segmented_copy", {})
                .get("engines", []),
                "linux_copy_network_mode": str(
                    platform_compatibility.get("platforms", {})
                    .get("linux", {})
                    .get("segmented_copy", {})
                    .get("network_mode")
                    or ""
                ),
                "macos_core": str(
                    platform_compatibility.get("platforms", {})
                    .get("macos", {})
                    .get("core_preflight")
                    or "NOT_RUN"
                ),
                "macos_copy": str(
                    platform_compatibility.get("platforms", {})
                    .get("macos", {})
                    .get("segmented_copy")
                    or "NOT_RUN"
                ),
                "not_verified": platform_compatibility.get("not_verified", []),
                "report": "benchmarks/reports/platform-compatibility-matrix-v3-20260805.json",
                "claim_boundary": str(
                    platform_compatibility.get("claim_boundary") or ""
                ),
            },
            "region_residual_diagnostic": {
                "status": str(
                    region_residual_diagnostic.get("status") or "NOT_RUN"
                ),
                "old_whole_page_risk_pages": int(
                    region_residual_diagnostic.get("baseline", {}).get(
                        "old_whole_page_risk_pages"
                    )
                    or 0
                ),
                "new_full_page_ocr_pages": int(
                    region_residual_diagnostic.get("region_risk_v1", {}).get(
                        "full_page_ocr_pages"
                    )
                    or 0
                ),
                "multi_column_pages": int(
                    region_residual_diagnostic.get("region_risk_v1", {}).get(
                        "multi_column_pages"
                    )
                    or 0
                ),
                "pre_region_jobs": int(
                    region_residual_diagnostic.get("region_risk_v1", {}).get(
                        "region_jobs"
                    )
                    or 0
                ),
                "pre_equivalent_pages": float(
                    region_residual_diagnostic.get("region_risk_v1", {}).get(
                        "equivalent_full_page_area"
                    )
                    or 0
                ),
                "residual_jobs": int(
                    region_residual_diagnostic.get(
                        "post_normalization_residuals", {}
                    ).get("selected_jobs")
                    or 0
                ),
                "residual_roles": region_residual_diagnostic.get(
                    "post_normalization_residuals", {}
                ).get("roles", {}),
                "rendered_regions": int(
                    region_residual_diagnostic.get(
                        "post_normalization_residuals", {}
                    ).get("rendered_regions")
                    or 0
                ),
                "residual_equivalent_pages": float(
                    region_residual_diagnostic.get(
                        "post_normalization_residuals", {}
                    ).get("equivalent_full_page_area")
                    or 0
                ),
                "florence_outputs": int(
                    region_residual_diagnostic.get(
                        "florence2_image_candidates", {}
                    ).get("tasks")
                    or 0
                ),
                "florence_nonempty": int(
                    region_residual_diagnostic.get(
                        "florence2_image_candidates", {}
                    ).get("nonempty_outputs")
                    or 0
                ),
                "florence_seconds": float(
                    region_residual_diagnostic.get(
                        "florence2_image_candidates", {}
                    ).get("total_specialist_seconds")
                    or 0
                ),
                "florence_material_errors": region_residual_diagnostic.get(
                    "florence2_image_candidates", {}
                ).get("observed_material_errors", []),
                "paddle_tasks": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("tasks")
                    or 0
                ),
                "paddle_completed": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("completed")
                    or 0
                ),
                "paddle_seconds": float(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("elapsed_seconds")
                    or 0
                ),
                "image_ocr_consensus": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("image_ocr_near_consensus")
                    or 0
                ),
                "image_ocr_items": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("image_ocr_items")
                    or 0
                ),
                "formula_structure_passed": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("formula_structure_gate_passed")
                    or 0
                ),
                "formula_candidate_items": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("formula_items")
                    or 0
                ),
                "chart_material_errors": int(
                    region_residual_diagnostic.get(
                        "paddle16_element_candidates", {}
                    ).get("chart_sample_material_errors")
                    or 0
                ),
                "visible_text_candidates": int(
                    region_residual_diagnostic.get(
                        "source_grounded_visible_text", {}
                    ).get("image_ocr_candidates")
                    or 0
                ),
                "visible_text_selected": int(
                    region_residual_diagnostic.get(
                        "source_grounded_visible_text", {}
                    ).get("source_grounded_accepted")
                    or 0
                ),
                "visible_text_duplicate_rejections": int(
                    region_residual_diagnostic.get(
                        "source_grounded_visible_text", {}
                    ).get("overlapping_text_duplicates")
                    or 0
                ),
                "decontaminated_jobs": int(
                    region_residual_diagnostic.get(
                        "input_decontamination", {}
                    ).get("changed_jobs")
                    or 0
                ),
                "text_leaks_before": int(
                    region_residual_diagnostic.get(
                        "input_decontamination", {}
                    ).get("before_text_leaks")
                    or 0
                ),
                "text_leaks_after": int(
                    region_residual_diagnostic.get(
                        "input_decontamination", {}
                    ).get("after_text_leaks")
                    or 0
                ),
                "decontamination_seconds": float(
                    region_residual_diagnostic.get(
                        "input_decontamination", {}
                    ).get("changed_jobs_elapsed_seconds")
                    or 0
                ),
                "combined_seconds": float(
                    region_residual_diagnostic.get("time_budget", {}).get(
                        "baseline_plus_florence_and_crop_seconds"
                    )
                    or 0
                ),
                "hard_budget_seconds": float(
                    region_residual_diagnostic.get("time_budget", {}).get(
                        "hard_seconds_100p"
                    )
                    or 0
                ),
                "within_budget": bool(
                    region_residual_diagnostic.get("time_budget", {}).get(
                        "within_budget"
                    )
                ),
                "qwen_candidate_status": str(
                    region_residual_diagnostic.get("next_model_candidate", {}).get(
                        "status"
                    )
                    or "NOT_PLANNED"
                ),
                "qwen_revision": str(
                    region_residual_diagnostic.get("next_model_candidate", {}).get(
                        "revision"
                    )
                    or ""
                ),
                "promoted": False,
                "report": "benchmarks/reports/resilient-region-residual-diagnostic-v1-20260804.json",
                "claim_boundary": str(
                    region_residual_diagnostic.get("claim_boundary") or ""
                ),
            },
            "confidence_routing": {
                "status": str(
                    confidence_routed_candidate.get("status") or "NOT_RUN"
                ),
                "policy_version": str(
                    confidence_routed_candidate.get("routing", {}).get(
                        "policy_version"
                    )
                    or ""
                ),
                "blocks": int(
                    confidence_routed_candidate.get("routing", {}).get(
                        "block_count"
                    )
                    or 0
                ),
                "review_blocks": int(
                    confidence_routed_candidate.get("routing", {}).get(
                        "review_block_count"
                    )
                    or 0
                ),
                "stage_counts": confidence_routed_candidate.get(
                    "routing", {}
                ).get("stage_counts", {}),
                "semantic_candidate_replacements": int(
                    confidence_routed_candidate.get("routing", {}).get(
                        "semantic_candidate_replacements"
                    )
                    or 0
                ),
                "confidence_thresholds_frozen": bool(
                    confidence_routed_candidate.get("routing", {}).get(
                        "confidence_thresholds_frozen"
                    )
                ),
                "browser_status": str(
                    confidence_routed_candidate.get("browser_contract", {}).get(
                        "status"
                    )
                    or "NOT_RUN"
                ),
                "score_eligible": bool(
                    confidence_routed_candidate.get("score_eligible")
                ),
                "promoted": bool(confidence_routed_candidate.get("promoted")),
                "claim_boundary": str(
                    confidence_routed_candidate.get("claim_boundary") or ""
                ),
            },
            "region_gold_review": {
                "status": str(region_gold.get("status") or ""),
                "items": int(region_gold.get("item_count") or 0),
                "axis_counts": region_gold.get("axis_counts", {}),
                "human_verified": bool(region_gold.get("human_verified")),
                "score_eligible": bool(region_gold.get("score_eligible")),
                "holdout": bool(region_gold.get("holdout")),
                "review_url": "/api/v1/research/region-gold-review",
                "claim_boundary": str(region_gold.get("claim_boundary") or ""),
            },
            "resilient_v12_human_review": {
                "status": str(resilient_v12_review.get("status") or "NOT_BUILT"),
                "items": int(
                    resilient_v12_review.get("counts", {}).get("total") or 0
                ),
                "formula_items": int(
                    resilient_v12_review.get("counts", {}).get("formula") or 0
                ),
                "text_supplement_items": int(
                    resilient_v12_review.get("counts", {}).get(
                        "text_supplement"
                    )
                    or 0
                ),
                "independent_reviewers_required": int(
                    resilient_v12_review.get("review_policy", {}).get(
                        "independent_reviewers_required"
                    )
                    or 0
                ),
                "score_eligible": bool(
                    resilient_v12_review.get("score_eligible")
                ),
                "holdout": bool(resilient_v12_review.get("holdout")),
                "review_url": "/api/v1/research/resilient-v12-human-review",
                "claim_boundary": str(
                    resilient_v12_review.get("claim_boundary") or ""
                ),
            },
            "composite_formula_blind_review": {
                "status": str(
                    composite_formula_blind_review.get("status") or "NOT_BUILT"
                ),
                "items": int(
                    composite_formula_blind_review.get("counts", {}).get("items")
                    or 0
                ),
                "candidates": int(
                    composite_formula_blind_review.get("counts", {}).get(
                        "candidates"
                    )
                    or 0
                ),
                "near_consensus_items": int(
                    composite_formula_blind_review.get("counts", {}).get(
                        "near_consensus_items"
                    )
                    or 0
                ),
                "no_near_consensus_items": int(
                    composite_formula_blind_review.get("counts", {}).get(
                        "no_near_consensus_items"
                    )
                    or 0
                ),
                "independent_reviewers_required": int(
                    composite_formula_blind_review.get("review_policy", {}).get(
                        "independent_reviewers_required"
                    )
                    or 0
                ),
                "human_verified": bool(
                    composite_formula_blind_review.get("human_verified")
                ),
                "score_eligible": bool(
                    composite_formula_blind_review.get("score_eligible")
                ),
                "automatic_replacement_allowed": bool(
                    composite_formula_blind_review.get(
                        "automatic_replacement_allowed"
                    )
                ),
                "review_url": "/api/v1/research/composite-formula-blind-review",
                "claim_boundary": str(
                    composite_formula_blind_review.get("claim_boundary") or ""
                ),
            },
            "image_semantics_gold_review": {
                "status": str(image_semantics_gold.get("status") or ""),
                "items": int(image_semantics_gold.get("item_count") or 0),
                "unique_pages": int(image_semantics_gold.get("unique_page_count") or 0),
                "attribute_coverage": image_semantics_gold.get("attribute_coverage", {}),
                "human_verified": bool(image_semantics_gold.get("human_verified")),
                "score_eligible": bool(image_semantics_gold.get("score_eligible")),
                "holdout": bool(image_semantics_gold.get("holdout")),
                "review_url": "/api/v1/research/image-semantics-gold-review",
                "claim_boundary": str(image_semantics_gold.get("claim_boundary") or ""),
            },
            "human_gold_readiness": {
                "status": str(human_gold_readiness.get("status") or "NOT_BUILT"),
                "queues": int(human_gold_readiness.get("queues") or 0),
                "unique_items": int(human_gold_readiness.get("unique_items") or 0),
                "axis_counts": human_gold_readiness.get("axis_counts", {}),
                "duplicate_image_items_removed_from_total": int(
                    human_gold_readiness.get(
                        "duplicate_image_items_removed_from_total"
                    )
                    or 0
                ),
                "independent_reviewers_required": int(
                    human_gold_readiness.get("review_policy", {}).get(
                        "independent_reviewers_required"
                    )
                    or 0
                ),
                "distinct_adjudicator_required_on_disagreement": bool(
                    human_gold_readiness.get("review_policy", {}).get(
                        "distinct_adjudicator_required_on_disagreement"
                    )
                ),
                "human_verified_items": int(
                    human_gold_submission_status.get("human_verified_items")
                    if "human_verified_items" in human_gold_submission_status
                    else human_gold_readiness.get("progress", {}).get("human_verified_items")
                    or 0
                ),
                "score_eligible_items": int(
                    human_gold_submission_status.get("score_eligible_items")
                    if "score_eligible_items" in human_gold_submission_status
                    else human_gold_readiness.get("progress", {}).get("score_eligible_items")
                    or 0
                ),
                "remaining_items": max(
                    0,
                    int(human_gold_readiness.get("unique_items") or 0)
                    - int(human_gold_submission_status.get("human_verified_items") or 0),
                ),
                "infrastructure_ready": bool(
                    human_gold_readiness.get("infrastructure_ready")
                ),
                "human_action_required": str(
                    human_gold_submission_status.get("status") or ""
                ) != "HUMAN_GOLD_COMPLETE_DEVELOPMENT_ONLY",
                "review_center_url": "/api/v1/research/human-gold-review-center",
                "operations_status": str(
                    human_gold_submission_status.get("status")
                    or human_gold_review_center.get("status")
                    or "NOT_BUILT"
                ),
                "lane_statuses": [
                    {
                        "id": str(item.get("id") or ""),
                        "items": int(item.get("items") or 0),
                        "valid_independent_reviews": int(
                            item.get("distinct_reviewers")
                            or item.get("valid_independent_reviews")
                            or 0
                        ),
                        "status": str(item.get("status") or ""),
                    }
                    for item in human_gold_submission_status.get("lanes", [])
                    if isinstance(item, dict)
                ],
                "writeback": {
                    "status": str(human_gold_writeback.get("status") or "NOT_BUILT"),
                    "implementation_ready": bool(
                        human_gold_writeback.get("implementation_ready")
                    ),
                    "supported_axes": human_gold_writeback.get("supported_axes", []),
                    "hash_bound": all(
                        bool(human_gold_writeback.get("gates", {}).get(name))
                        for name in (
                            "source_pdf_sha256_bound",
                            "input_document_sha256_bound",
                            "authority_sha256_bound",
                        )
                    ),
                    "production_writeback_executed": bool(
                        human_gold_writeback.get("production_writeback_executed")
                    ),
                    "actual_applied_items": int(
                        human_gold_writeback.get("actual_applied_items") or 0
                    ),
                    "cross_model_consensus_is_authority": bool(
                        human_gold_writeback.get("gates", {}).get(
                            "cross_model_consensus_is_authority"
                        )
                    ),
                },
                "holdout": bool(human_gold_readiness.get("holdout")),
                "report": "benchmarks/reports/human-gold-readiness-v1-20260805.json",
                "claim_boundary": str(
                    human_gold_readiness.get("claim_boundary") or ""
                ),
            },
            "real_crossdomain_human_gold": {
                "status": str(
                    real_crossdomain_submission_status.get("status")
                    or real_crossdomain_human_gold.get("status")
                    or "NOT_BUILT"
                ),
                "items": int(
                    real_crossdomain_human_gold.get("independent_page_count")
                    or len(real_crossdomain_human_gold.get("items", []))
                    or 0
                ),
                "human_verified": int(
                    real_crossdomain_submission_status.get("human_verified_items")
                    if "human_verified_items" in real_crossdomain_submission_status
                    else real_crossdomain_human_gold.get("human_verified")
                    or 0
                ),
                "score_eligible": int(
                    real_crossdomain_submission_status.get("score_eligible_items")
                    if "score_eligible_items" in real_crossdomain_submission_status
                    else real_crossdomain_human_gold.get("score_eligible")
                    or 0
                ),
                "valid_files": int(
                    real_crossdomain_submission_status.get("valid_files") or 0
                ),
                "distinct_reviewers": int(
                    real_crossdomain_submission_status.get("distinct_reviewers") or 0
                ),
                "corpora": {
                    str(corpus): sum(
                        1
                        for item in real_crossdomain_human_gold.get("items", [])
                        if isinstance(item, dict)
                        and item.get("corpus") == corpus
                    )
                    for corpus in ("omnidocbench", "olmocr")
                },
                "holdout": bool(real_crossdomain_human_gold.get("holdout")),
                "derived_pages": int(
                    real_crossdomain_human_gold.get("derived_page_count") or 0
                ),
                "manifest_sha256": real_crossdomain_manifest_sha,
                "manifest": str(real_crossdomain_path.relative_to(PROJECT_ROOT)).replace(
                    "\\", "/"
                ),
                "workbench": "benchmarks/gold-candidates/real-crossdomain-human-gold-v1-20260806/review.html",
                "reviewers_required": int(
                    real_crossdomain_human_gold.get("review_policy", {}).get(
                        "required_independent_reviewers"
                    )
                    or 2
                ),
                "claim_boundary": str(
                    real_crossdomain_human_gold.get("claim_boundary") or ""
                ),
                "queue_audit_status": str(
                    real_crossdomain_queue_audit.get("status") or "NOT_RUN"
                ),
                "queue_assets_verified": int(
                    real_crossdomain_queue_audit.get("asset_hash_matches") or 0
                ),
                "queue_blank_review_contracts": int(
                    real_crossdomain_queue_audit.get("blank_review_contracts") or 0
                ),
                "queue_audit_checks_passed": sum(
                    bool(value)
                    for value in (
                        real_crossdomain_queue_audit.get("checks", {})
                        if isinstance(real_crossdomain_queue_audit.get("checks", {}), dict)
                        else {}
                    ).values()
                ),
                "queue_audit_checks_total": len(
                    real_crossdomain_queue_audit.get("checks", {})
                    if isinstance(real_crossdomain_queue_audit.get("checks", {}), dict)
                    else {}
                ),
                "queue_audit_report": "benchmarks/reports/real-crossdomain-human-gold-queue-audit-20260806.json",
            },
            "structure_method_matrix": {
                "status": str(structure_method_matrix.get("status") or "NOT_BUILT"),
                "holdout": bool(structure_method_matrix.get("holdout")),
                "full_richtext_score_eligible": bool(
                    structure_method_matrix.get("full_richtext_score_eligible")
                ),
                "same_pages_for_all_methods_per_axis": bool(
                    structure_method_matrix.get("same_pages_for_all_methods_per_axis")
                ),
                "selection_prediction_blind": bool(
                    structure_method_matrix.get("selection_prediction_blind")
                ),
                "table": {
                    "pages": int(
                        structure_method_matrix.get("axes", {})
                        .get("table", {})
                        .get("same_page_count")
                        or 0
                    ),
                    "mineru_quality": float(
                        structure_method_matrix.get("axes", {})
                        .get("table", {})
                        .get("mineru", {})
                        .get("mean_quality")
                        or 0
                    ),
                    "docling_quality": float(
                        structure_method_matrix.get("axes", {})
                        .get("table", {})
                        .get("docling", {})
                        .get("mean_quality")
                        or 0
                    ),
                    "wins": structure_method_matrix.get("axes", {})
                    .get("table", {})
                    .get("wins", {}),
                },
                "reading_order": {
                    "pages": int(
                        structure_method_matrix.get("axes", {})
                        .get("reading_order", {})
                        .get("same_page_count")
                        or 0
                    ),
                    "mineru_quality": float(
                        structure_method_matrix.get("axes", {})
                        .get("reading_order", {})
                        .get("mineru", {})
                        .get("mean_quality")
                        or 0
                    ),
                    "docling_quality": float(
                        structure_method_matrix.get("axes", {})
                        .get("reading_order", {})
                        .get("docling", {})
                        .get("mean_quality")
                        or 0
                    ),
                    "wins": structure_method_matrix.get("axes", {})
                    .get("reading_order", {})
                    .get("wins", {}),
                },
                "mineru_seconds_per_100_pages": float(
                    structure_method_runs.get("mineru-3.4.4-hybrid-high", {}).get(
                        "seconds_per_100_pages_linear"
                    )
                    or 0
                ),
                "mineru_within_budget": bool(
                    structure_method_runs.get("mineru-3.4.4-hybrid-high", {}).get(
                        "within_strict_100_page_budget"
                    )
                ),
                "docling_seconds_per_100_pages": float(
                    structure_method_runs.get(
                        "docling-2.114.0-standard-accurate", {}
                    ).get("seconds_per_100_pages_linear")
                    or 0
                ),
                "docling_within_budget": bool(
                    structure_method_runs.get(
                        "docling-2.114.0-standard-accurate", {}
                    ).get("within_strict_100_page_budget")
                ),
                "report": "benchmarks/reports/structure40-mineru-docling-same-page-matrix-v1-20260805.json",
                "claim_boundary": str(
                    structure_method_matrix.get("claim_boundary") or ""
                ),
            },
            "budgeted_structure_prerouter": {
                "status": str(
                    budgeted_structure_prerouter.get("status") or "NOT_BUILT"
                ),
                "holdout": bool(budgeted_structure_prerouter.get("holdout")),
                "promoted": bool(budgeted_structure_prerouter.get("promoted")),
                "gold_used_at_inference": bool(
                    budgeted_structure_prerouter.get("gold_used_at_inference")
                ),
                "gold_used_for_development_weight_fitting": bool(
                    budgeted_structure_prerouter.get(
                        "gold_used_for_development_weight_fitting"
                    )
                ),
                "specialist_page_slots": int(
                    budgeted_structure_prerouter.get("budget", {}).get(
                        "specialist_page_slots"
                    )
                    or 0
                ),
                "selected_specialist_pages": int(
                    budgeted_structure_prerouter.get("budget", {}).get(
                        "selected_specialist_pages"
                    )
                    or 0
                ),
                "projected_seconds_per_100_pages": float(
                    budgeted_structure_prerouter.get("budget", {}).get(
                        "projected_seconds_per_100_pages"
                    )
                    or 0
                ),
                "within_budget_projection": bool(
                    budgeted_structure_prerouter.get("budget", {}).get(
                        "within_budget_projection"
                    )
                ),
                "actual_selected_page_runtime_measured": bool(
                    budgeted_structure_prerouter.get("budget", {}).get(
                        "actual_selected_page_runtime_measured"
                    )
                ),
                "oof_pearson": float(
                    budgeted_structure_prerouter.get("model", {}).get(
                        "oof_pearson_predicted_vs_actual_gain"
                    )
                    or 0
                ),
                "docling_baseline_quality": float(
                    budgeted_structure_prerouter.get("quality", {})
                    .get("aggregate_40_axis_items", {})
                    .get("docling_baseline_mean")
                    or 0
                ),
                "budgeted_route_quality": float(
                    budgeted_structure_prerouter.get("quality", {})
                    .get("aggregate_40_axis_items", {})
                    .get("budgeted_route_mean")
                    or 0
                ),
                "route_minus_docling": float(
                    budgeted_structure_prerouter.get("quality", {})
                    .get("aggregate_40_axis_items", {})
                    .get("route_minus_docling")
                    or 0
                ),
                "table_gain": float(
                    budgeted_structure_prerouter.get("quality", {})
                    .get("table", {})
                    .get("route_minus_docling")
                    or 0
                ),
                "reading_order_gain": float(
                    budgeted_structure_prerouter.get("quality", {})
                    .get("reading_order", {})
                    .get("route_minus_docling")
                    or 0
                ),
                "positive_selected_pages": int(
                    budgeted_structure_prerouter.get("policy", {}).get(
                        "selected_pages_with_positive_actual_gain_posthoc"
                    )
                    or 0
                ),
                "nonpositive_selected_pages": int(
                    budgeted_structure_prerouter.get("policy", {}).get(
                        "selected_pages_with_nonpositive_actual_gain_posthoc"
                    )
                    or 0
                ),
                "random_mean_gain": float(
                    budgeted_structure_prerouter.get(
                        "budget_matched_random_reference", {}
                    ).get("mean_route_minus_docling")
                    or 0
                ),
                "random_percentile": float(
                    budgeted_structure_prerouter.get(
                        "budget_matched_random_reference", {}
                    ).get("fraction_draws_at_or_below_oof_policy")
                    or 0
                ),
                "oracle_quality": float(
                    budgeted_structure_prerouter.get(
                        "budget_matched_oracle_upper_bound", {}
                    )
                    .get("quality", {})
                    .get("aggregate_40_axis_items", {})
                    .get("budgeted_route_mean")
                    or 0
                ),
                "report": "benchmarks/reports/budgeted-structure-prerouter-oof-v1-20260805.json",
                "claim_boundary": str(
                    budgeted_structure_prerouter.get("claim_boundary") or ""
                ),
            },
            "picture_semantics_experiment": {
                "status": str(picture_semantics.get("status") or ""),
                "model": str(
                    picture_semantics.get("model", {}).get("repository") or ""
                ),
                "revision": str(
                    picture_semantics.get("model", {}).get("revision") or ""
                ),
                "upstream_status": str(
                    picture_semantics.get("model", {}).get("upstream_status") or ""
                ),
                "items": int(picture_semantics.get("input_count") or 0),
                "tasks": int(
                    picture_semantics.get("runtime", {}).get("task_count") or 0
                ),
                "model_load_seconds": float(
                    picture_semantics.get("runtime", {}).get("model_load_seconds")
                    or 0
                ),
                "experiment_seconds": float(
                    picture_semantics.get("runtime", {}).get("experiment_seconds")
                    or 0
                ),
                "gpu_allocated_mib": float(
                    picture_semantics.get("runtime", {}).get("model_gpu_allocated_mib")
                    or 0
                ),
                "nonempty_raw_outputs": int(
                    picture_semantics.get("output_health", {}).get(
                        "nonempty_raw_outputs"
                    )
                    or 0
                ),
                "unicode_replacement_characters": int(
                    picture_semantics.get("output_health", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "dense_region_nonempty_items": int(
                    picture_semantics.get("output_health", {}).get(
                        "dense_region_nonempty_items"
                    )
                    or 0
                ),
                "obvious_material_errors": int(
                    picture_semantics_audit.get("summary", {}).get(
                        "items_with_obvious_material_error"
                    )
                    or 0
                ),
                "score_eligible": bool(picture_semantics.get("score_eligible")),
                "promoted": bool(picture_semantics.get("promoted")),
                "claim_boundary": str(picture_semantics.get("claim_boundary") or ""),
            },
            "picture_semantics_cpu_experiment": {
                "status": str(picture_semantics_cpu.get("status") or ""),
                "model": str(
                    picture_semantics_cpu.get("model", {}).get("repository") or ""
                ),
                "revision": str(
                    picture_semantics_cpu.get("model", {}).get("revision") or ""
                ),
                "device": str(
                    picture_semantics_cpu.get("runtime", {}).get("device")
                    or picture_semantics_cpu.get("runtime", {}).get("requested_device")
                    or ""
                ),
                "items": int(picture_semantics_cpu.get("input_count") or 0),
                "tasks": int(
                    picture_semantics_cpu.get("runtime", {}).get("task_count") or 0
                ),
                "model_load_seconds": float(
                    picture_semantics_cpu.get("runtime", {}).get("model_load_seconds")
                    or 0
                ),
                "experiment_seconds": float(
                    picture_semantics_cpu.get("runtime", {}).get("experiment_seconds")
                    or 0
                ),
                "seconds_per_100_images": float(
                    picture_semantics_cpu.get("runtime", {}).get("seconds_per_100_images")
                    or 0
                ),
                "nonempty_raw_outputs": int(
                    picture_semantics_cpu.get("output_health", {}).get(
                        "nonempty_raw_outputs"
                    )
                    or 0
                ),
                "unicode_replacement_characters": int(
                    picture_semantics_cpu.get("output_health", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "dense_region_nonempty_items": int(
                    picture_semantics_cpu.get("output_health", {}).get(
                        "dense_region_nonempty_items"
                    )
                    or 0
                ),
                "score_eligible": bool(picture_semantics_cpu.get("score_eligible")),
                "promoted": bool(picture_semantics_cpu.get("promoted")),
                "claim_boundary": str(
                    picture_semantics_cpu.get("claim_boundary") or ""
                ),
            },
            "picture_semantics_cpu_fixed20_experiment": {
                "status": str(picture_semantics_cpu_fixed20.get("status") or ""),
                "model": str(
                    picture_semantics_cpu_fixed20.get("model", {}).get(
                        "repository"
                    )
                    or ""
                ),
                "revision": str(
                    picture_semantics_cpu_fixed20.get("model", {}).get(
                        "revision"
                    )
                    or ""
                ),
                "device": str(
                    picture_semantics_cpu_fixed20.get("runtime", {}).get("device")
                    or picture_semantics_cpu_fixed20.get("runtime", {}).get(
                        "requested_device"
                    )
                    or ""
                ),
                "items": int(picture_semantics_cpu_fixed20.get("input_count") or 0),
                "tasks": int(
                    picture_semantics_cpu_fixed20.get("runtime", {}).get(
                        "task_count"
                    )
                    or 0
                ),
                "model_load_seconds": float(
                    picture_semantics_cpu_fixed20.get("runtime", {}).get(
                        "model_load_seconds"
                    )
                    or 0
                ),
                "experiment_seconds": float(
                    picture_semantics_cpu_fixed20.get("runtime", {}).get(
                        "experiment_seconds"
                    )
                    or 0
                ),
                "seconds_per_100_images": float(
                    picture_semantics_cpu_fixed20.get("runtime", {}).get(
                        "seconds_per_100_images"
                    )
                    or 0
                ),
                "nonempty_raw_outputs": int(
                    picture_semantics_cpu_fixed20.get("output_health", {}).get(
                        "nonempty_raw_outputs"
                    )
                    or 0
                ),
                "unicode_replacement_characters": int(
                    picture_semantics_cpu_fixed20.get("output_health", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "dense_region_nonempty_items": int(
                    picture_semantics_cpu_fixed20.get("output_health", {}).get(
                        "dense_region_nonempty_items"
                    )
                    or 0
                ),
                "score_eligible": bool(picture_semantics_cpu_fixed20.get("score_eligible")),
                "promoted": bool(picture_semantics_cpu_fixed20.get("promoted")),
                "claim_boundary": str(
                    picture_semantics_cpu_fixed20.get("claim_boundary") or ""
                ),
            },
            "glm_picture_text_experiment": {
                "status": str(glm_picture_text.get("status") or ""),
                "model": str(glm_picture_text.get("model", {}).get("repository") or ""),
                "revision": str(glm_picture_text.get("model", {}).get("revision") or ""),
                "items": int(glm_picture_text.get("input_count") or 0),
                "model_load_seconds": float(
                    glm_picture_text.get("runtime", {}).get("model_load_seconds") or 0
                ),
                "experiment_seconds": float(
                    glm_picture_text.get("runtime", {}).get("experiment_seconds") or 0
                ),
                "gpu_allocated_mib": float(
                    glm_picture_text.get("runtime", {}).get("model_gpu_allocated_mib") or 0
                ),
                "nonempty_outputs": int(
                    glm_picture_text.get("output_health", {}).get("nonempty_outputs")
                    or 0
                ),
                "unicode_replacement_characters": int(
                    glm_picture_text.get("output_health", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "obvious_transcription_defects": int(
                    glm_picture_text_audit.get("summary", {}).get(
                        "items_with_obvious_transcription_defect"
                    )
                    or 0
                ),
                "score_eligible": bool(glm_picture_text.get("score_eligible")),
                "promoted": bool(glm_picture_text.get("promoted")),
                "claim_boundary": str(glm_picture_text.get("claim_boundary") or ""),
            },
            "paddle_picture_regions_experiment": {
                "status": str(paddle_picture_regions.get("status") or ""),
                "model": str(
                    paddle_picture_regions.get("model", {}).get("repository") or ""
                ),
                "revision": str(
                    paddle_picture_regions.get("model", {}).get("revision") or ""
                ),
                "server": str(
                    paddle_picture_regions.get("model", {}).get("server") or ""
                ),
                "items": int(paddle_picture_regions.get("input_count") or 0),
                "tasks": int(
                    paddle_picture_regions.get("runtime", {}).get("task_count") or 0
                ),
                "experiment_seconds": float(
                    paddle_picture_regions.get("runtime", {}).get(
                        "experiment_seconds"
                    )
                    or 0
                ),
                "nonempty_outputs": int(
                    paddle_picture_regions.get("output_health", {}).get(
                        "nonempty_outputs"
                    )
                    or 0
                ),
                "unicode_replacement_characters": int(
                    paddle_picture_regions.get("output_health", {}).get(
                        "unicode_replacement_characters"
                    )
                    or 0
                ),
                "obvious_transcription_defects": int(
                    paddle_picture_regions_audit.get("summary", {}).get(
                        "items_with_obvious_transcription_defect"
                    )
                    or 0
                ),
                "score_eligible": bool(
                    paddle_picture_regions.get("score_eligible")
                ),
                "promoted": bool(paddle_picture_regions.get("promoted")),
                "claim_boundary": str(
                    paddle_picture_regions.get("claim_boundary") or ""
                ),
            },
            "picture_candidate_bundle": {
                "status": str(picture_candidate_bundle.get("status") or ""),
                "items": int(picture_candidate_bundle.get("item_count") or 0),
                "providers": int(
                    picture_candidate_bundle.get("candidate_provider_count") or 0
                ),
                "selected_items": sum(
                    item.get("selection") is not None
                    for item in picture_candidate_bundle.get("items", [])
                    if isinstance(item, dict)
                ),
                "automatic_selection_performed": bool(
                    picture_candidate_bundle.get("automatic_selection_performed")
                ),
                "gold_or_review_content_loaded": bool(
                    picture_candidate_bundle.get("gold_or_review_content_loaded")
                ),
                "score_eligible": bool(
                    picture_candidate_bundle.get("score_eligible")
                ),
                "promoted": bool(picture_candidate_bundle.get("promoted")),
                "claim_boundary": str(
                    picture_candidate_bundle.get("claim_boundary") or ""
                ),
            },
            "picture_candidate_bundle_v2": {
                "status": str(picture_candidate_bundle_v2.get("status") or "NOT_BUILT"),
                "items": int(picture_candidate_bundle_v2.get("item_count") or 0),
                "providers": int(
                    picture_candidate_bundle_v2.get("candidate_provider_count") or 0
                ),
                "selected_items": sum(
                    item.get("selection") is not None
                    for item in picture_candidate_bundle_v2.get("items", [])
                    if isinstance(item, dict)
                ),
                "automatic_selection_performed": bool(
                    picture_candidate_bundle_v2.get("automatic_selection_performed")
                ),
                "gold_or_review_content_loaded": bool(
                    picture_candidate_bundle_v2.get("gold_or_review_content_loaded")
                ),
                "reference_manifest_loaded": bool(
                    picture_candidate_bundle_v2.get("reference_manifest_loaded")
                ),
                "score_eligible": bool(
                    picture_candidate_bundle_v2.get("score_eligible")
                ),
                "promoted": bool(picture_candidate_bundle_v2.get("promoted")),
                "provider_health": [
                    {
                        "provider": str(source.get("provider") or ""),
                        "tasks": int(
                            source.get("output_health", {}).get("task_outputs")
                            or source.get("output_health", {}).get("outputs")
                            or 0
                        ),
                        "nonempty": int(
                            source.get("output_health", {}).get("nonempty_raw_outputs")
                            or source.get("output_health", {}).get("nonempty_outputs")
                            or 0
                        ),
                        "unicode_replacement_characters": int(
                            source.get("output_health", {}).get(
                                "unicode_replacement_characters"
                            )
                            or 0
                        ),
                        "experiment_seconds": float(
                            source.get("runtime", {}).get("experiment_seconds") or 0
                        ),
                    }
                    for source in picture_candidate_bundle_v2.get("sources", [])
                    if isinstance(source, dict)
                ],
                "report": "benchmarks/reports/picture-region-candidate-bundle-fixed20-v2-20260805.json",
                "claim_boundary": str(
                    picture_candidate_bundle_v2.get("claim_boundary") or ""
                ),
            },
            "image_candidate_attachment_contract": {
                "status": "IMPLEMENTED_REVIEW_ONLY",
                "matching": "exact-block-id-or-image-sha256-only",
                "candidate_items_available": int(
                    picture_candidate_bundle_v2.get("item_count") or 0
                ),
                "providers_available": int(
                    picture_candidate_bundle_v2.get("candidate_provider_count") or 0
                ),
                "semantic_replacements": 0,
                "copy_boundary_preserved": True,
                "image_description_coverage_impact": 0.0,
                "score_eligible": False,
                "gold_required_for_selection": True,
                "test": "tests/test_fusion.py::test_image_candidate_bundle_is_attached_as_review_only_and_rendered_outside_copy",
                "claim_boundary": (
                    "The attachment path exposes local model candidates for exact-match review. "
                    "It never selects image semantics, changes copy text, or increases coverage "
                    "without independent Human Gold."
                ),
            },
            "formula_inline_syntax_probe": {
                "status": str(formula_inline_probe.get("status") or "NOT_RUN"),
                "formula_count": int(
                    formula_inline_probe.get("observed", {}).get("formula_count") or 0
                ),
                "structural_errors_before": int(
                    formula_inline_probe.get("observed", {}).get(
                        "structural_errors_before"
                    )
                    or 0
                ),
                "structural_errors_after": int(
                    formula_inline_probe.get("observed", {}).get(
                        "structural_errors_after"
                    )
                    or 0
                ),
                "changed_formula_ids": list(
                    formula_inline_probe.get("observed", {}).get(
                        "changed_formula_ids", []
                    )
                    or []
                ),
                "score_eligible": bool(formula_inline_probe.get("verification", {}).get("score_eligible")),
                "gpu_rerun": bool(formula_inline_probe.get("input", {}).get("gpu_rerun")),
                "report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-inline-underline-repair-probe-20260806.json",
                "claim_boundary": str(formula_inline_probe.get("claim_boundary") or ""),
            },
            "nearby_image_caption_probe": {
                "status": str(nearby_caption_probe.get("status") or "NOT_RUN"),
                "source_pages": int(nearby_caption_probe.get("source_pages") or 0),
                "source_blocks": int(nearby_caption_probe.get("source_blocks") or 0),
                "image_blocks": int(nearby_caption_probe.get("image_blocks") or 0),
                "eligible_caption_blocks": int(
                    nearby_caption_probe.get("eligible_caption_blocks") or 0
                ),
                "matched_items": int(nearby_caption_probe.get("matched_items") or 0),
                "ambiguous_caption_blocks": int(
                    nearby_caption_probe.get("ambiguous_caption_blocks") or 0
                ),
                "automatic_selection_performed": bool(
                    nearby_caption_probe.get("automatic_selection_performed")
                ),
                "primary_semantics_changed": bool(
                    nearby_caption_probe.get("primary_semantics_changed")
                ),
                "copy_boundary_preserved": bool(
                    nearby_caption_probe.get("copy_boundary_preserved")
                ),
                "score_eligible": bool(nearby_caption_probe.get("score_eligible")),
                "report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-nearby-image-caption-probe-v2-20260806.json",
                "claim_boundary": str(nearby_caption_probe.get("claim_boundary") or ""),
            },
            "image_crop_fallback_probe": {
                "status": str(image_crop_probe.get("status") or "NOT_RUN"),
                "image_blocks": int(image_crop_probe.get("image_blocks") or 0),
                "crops_generated": int(image_crop_probe.get("crops_generated") or 0),
                "crop_coverage": float(image_crop_probe.get("crop_coverage") or 0),
                "pages_rendered": int(image_crop_probe.get("pages_rendered") or 0),
                "dpi": int(image_crop_probe.get("dpi") or 0),
                "source_sha256_matches_run": bool(
                    image_crop_probe.get("source_sha256_matches_run")
                ),
                "primary_semantics_changed": bool(
                    image_crop_probe.get("primary_semantics_changed")
                ),
                "score_eligible": bool(image_crop_probe.get("score_eligible")),
                "report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-image-crop-fallback-probe-20260806.json",
                "derived_export_report": "benchmarks/reports/paddle-vllm-cpu-layout-holdout50-image-crop-fallback-export-audit-20260806.json",
                "claim_boundary": str(image_crop_probe.get("claim_boundary") or ""),
            },
            "infinity_picture_regions_experiment": {
                "status": str(infinity_picture_regions.get("status") or ""),
                "model": str(
                    infinity_picture_regions.get("model", {}).get("repository")
                    or ""
                ),
                "revision": str(
                    infinity_picture_regions.get("model", {}).get("revision")
                    or ""
                ),
                "items": int(infinity_picture_regions.get("input_count") or 0),
                "model_load_seconds": float(
                    infinity_picture_regions.get("runtime", {}).get(
                        "model_load_seconds"
                    )
                    or 0
                ),
                "experiment_seconds": float(
                    infinity_picture_regions.get("runtime", {}).get(
                        "experiment_seconds"
                    )
                    or 0
                ),
                "peak_gpu_allocated_mib": float(
                    infinity_picture_regions.get("runtime", {}).get(
                        "peak_gpu_allocated_mib"
                    )
                    or 0
                ),
                "json_parse_complete": int(
                    infinity_picture_regions.get("output_health", {}).get(
                        "json_parse_complete"
                    )
                    or 0
                ),
                "items_with_nonempty_element_text": int(
                    infinity_picture_regions.get("output_health", {}).get(
                        "items_with_nonempty_element_text"
                    )
                    or 0
                ),
                "linear_seconds_per_100_regions": float(
                    infinity_picture_regions.get("cost_projection", {}).get(
                        "linear_seconds_per_100_regions"
                    )
                    or 0
                ),
                "routing_decision": str(
                    infinity_picture_regions_audit.get("routing_decision") or ""
                ),
                "obvious_scope_failures": int(
                    infinity_picture_regions_audit.get("summary", {}).get(
                        "items_with_obvious_scope_failure"
                    )
                    or 0
                ),
                "score_eligible": bool(
                    infinity_picture_regions.get("score_eligible")
                ),
                "promoted": bool(infinity_picture_regions.get("promoted")),
                "claim_boundary": str(
                    infinity_picture_regions.get("claim_boundary") or ""
                ),
            },
            "accuracy_frontier": {
                "accuracy_leader": {
                    "profile": str(accuracy_leader.get("profile") or ""),
                    "passed": int(accuracy_leader.get("passed") or 0),
                    "total": int(accuracy_leader.get("total") or 0),
                    "seconds_per_100_pages": float(
                        accuracy_leader.get("extrapolated_seconds_per_100_pages")
                        or 0
                    ),
                    "within_budget": bool(
                        accuracy_leader.get("within_extrapolated_budget")
                    ),
                },
                "budget_leader": {
                    "profile": str(budget_leader.get("name") or ""),
                    "passed": int(budget_leader.get("passed") or 0),
                    "total": int(budget_leader.get("total") or 0),
                    "seconds_per_100_pages": float(
                        budget_leader.get("extrapolated_seconds_per_100_pages")
                        or 0
                    ),
                    "within_budget": bool(
                        budget_leader.get("within_extrapolated_budget")
                    ),
                },
                "measured_pages": int(
                    time_frontier.get("benchmark", {}).get("pages") or 0
                ),
                "budget_seconds_per_100_pages": float(
                    time_frontier.get("budget", {}).get(
                        "strict_less_than_seconds_per_100_pages"
                    )
                    or 0
                ),
                "diagnostic_oracles": [
                    {
                        "kind": str(item.get("kind") or ""),
                        "passed": int(item.get("passed") or 0),
                        "total": int(item.get("total") or 0),
                        "seconds_per_100_pages": float(
                            item.get("seconds_per_100_pages") or 0
                        ),
                        "deployable": bool(item.get("deployable")),
                        "gold_used": bool(
                            item.get("gold_used_for_route_optimization")
                        ),
                    }
                    for item in time_frontier.get("diagnostic_oracles", [])
                    if isinstance(item, dict)
                ],
            },
            "quality_gates": {
                "source_integrity": True,
                "visual_qa": True,
                "underline_geometry": True,
                "holdout_used": False,
                "public_benchmark": True,
                "actual_100_page_budget": True,
                "actual_100_page_complete": True,
                "actual_100_page_formula_perfect": int(
                    actual_100_metrics.get("formula_structural_failures") or 0
                )
                == 0,
                "actual_100_page_images_described": float(
                    actual_100_metrics.get("image_description_coverage") or 0
                )
                == 1.0,
                "segmented_copy_real_browser": bool(
                    segmented_copy_browser.get("status") == "PASSED"
                    and all(
                        value is True
                        for value in segmented_copy_browser.get("gates", {}).values()
                    )
                ),
                "segmented_copy_linux_three_engine": bool(
                    segmented_copy_linux.get("status") == "PASSED"
                    and all(
                        value is True
                        for value in segmented_copy_linux.get("gates", {}).values()
                    )
                ),
            },
            "segmented_copy_browser": {
                "status": str(segmented_copy_browser.get("status") or "NOT_RUN"),
                "host_platform": str(segmented_copy_browser.get("host_platform") or ""),
                "input_bytes": int(segmented_copy_browser.get("input_bytes") or 0),
                "browsers": [
                    {
                        "browser": str(item.get("browser") or ""),
                        "version": str(item.get("version") or ""),
                        "blocks": int(item.get("structure", {}).get("blocks") or 0),
                        "formula_blocks": int(
                            item.get("structure", {}).get("formulaBlocks") or 0
                        ),
                        "rendered_katex": int(
                            item.get("structure", {}).get("renderedKatex") or 0
                        ),
                        "representative_copies": len(
                            item.get("representativeRichCopies", [])
                        ),
                        "actual_clipboard_exact": bool(
                            item.get("actualBrowserClipboard", {}).get(
                                "exactPlainMatch"
                            )
                            and item.get("actualBrowserClipboard", {}).get(
                                "exactHtmlMatch"
                            )
                        ),
                    }
                    for item in segmented_copy_browser.get("browsers", [])
                    if isinstance(item, dict)
                ],
                "gates": segmented_copy_browser.get("gates", {}),
                "claim_boundary": str(
                    segmented_copy_browser.get("claim_boundary") or ""
                ),
            },
            "segmented_copy_linux": {
                "status": str(segmented_copy_linux.get("status") or "NOT_RUN"),
                "execution_profile": str(
                    segmented_copy_linux.get("execution_profile") or ""
                ),
                "host_platform": str(segmented_copy_linux.get("host_platform") or ""),
                "container_image": str(
                    segmented_copy_linux.get("runtime_provenance", {}).get(
                        "container_image"
                    )
                    or ""
                ),
                "container_digest": str(
                    segmented_copy_linux.get("runtime_provenance", {}).get(
                        "container_digest"
                    )
                    or ""
                ),
                "network_mode": str(
                    segmented_copy_linux.get("runtime_provenance", {}).get(
                        "network_mode"
                    )
                    or ""
                ),
                "browsers": [
                    {
                        "browser": str(item.get("browser") or ""),
                        "engine": str(item.get("engine") or ""),
                        "version": str(item.get("version") or ""),
                        "blocks": int(item.get("structure", {}).get("blocks") or 0),
                        "formula_blocks": int(
                            item.get("structure", {}).get("formulaBlocks") or 0
                        ),
                        "rendered_katex": int(
                            item.get("structure", {}).get("renderedKatex") or 0
                        ),
                        "actual_plain_exact": bool(
                            item.get("actualBrowserClipboard", {}).get(
                                "exactPlainMatch"
                            )
                        ),
                        "rich_html_supported": bool(
                            item.get("actualBrowserClipboard", {}).get(
                                "richHtmlSupported"
                            )
                        ),
                        "actual_html_exact": (
                            item.get("actualBrowserClipboard", {}).get(
                                "exactHtmlMatch"
                            )
                        ),
                    }
                    for item in segmented_copy_linux.get("browsers", [])
                    if isinstance(item, dict)
                ],
                "gates": segmented_copy_linux.get("gates", {}),
                "claim_boundary": str(
                    segmented_copy_linux.get("claim_boundary") or ""
                ),
            },
            "progression": progression,
            "pipeline": [
                {"id": "audit", "label": "输入审计", "detail": "哈希、字体、对象、页面"},
                {"id": "route", "label": "页面路由", "detail": "原生、扫描、混合"},
                {"id": "extract", "label": "双路径提取", "detail": "对象快路径 + 选择性模型"},
                {"id": "fuse", "label": "文档图融合", "detail": "坐标、来源、冲突"},
                {"id": "verify", "label": "约束单调门", "detail": "零回退、失败闭合"},
                {"id": "export", "label": "双层输出", "detail": "富文本 + 逐页原貌"},
            ],
            "outputs": ["HTML", "Markdown", "JSON", "纯文本", "逐页原貌"],
            "experience_document": "doc/文档解析框架设计经验.html",
            "experience_url": "/api/v1/docs/pdf-richtext-design",
            "claim_boundary": str(time_frontier.get("claim_boundary") or ""),
            "updated_at": datetime.fromtimestamp(
                max(path.stat().st_mtime for path in required_solution_files), UTC
            ).isoformat(),
        }
    omnidocbench_dev_baseline: dict[str, Any] = {}
    omnidoc_dev_root = BENCHMARK_RUNS / "omnidocbench-dev-20260730"
    primary_path = omnidoc_dev_root / "mineru-hybrid-high" / "experiment.json"
    merged_path = (
        omnidoc_dev_root
        / "mineru-hybrid-high"
        / "merged-experiment-short-root.json"
    )
    first_recovery_path = (
        omnidoc_dev_root
        / "mineru-hybrid-high-short-path-recovery"
        / "experiment.json"
    )
    short_root_recovery_path = (
        omnidoc_dev_root
        / "mineru-hybrid-high-short-root-recovery-v2"
        / "experiment.json"
    )
    legacy_official_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-mineru-3.4.4-hybrid-high-20260730.json"
    )
    completed_official_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-mineru-3.4.4-hybrid-high-official-20260803.json"
    )
    official_path = (
        completed_official_path
        if completed_official_path.exists()
        else legacy_official_path
    )
    evaluator_lock_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-official-evaluator-lock-20260730.json"
    )
    failure_analysis_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-mineru-3.4.4-official-failure-analysis-20260803.json"
    )
    diagnostic_comparison_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-worst-8p-method-comparison-20260803.json"
    )
    quality_probe_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-mineru-gold-free-quality-probes-v2-20260803.json"
    )
    cross_parser_path = (
        BENCHMARK_REPORTS
        / "omnidocbench-dev-mineru-docling-cross-parser-complementarity-20260803.json"
    )
    primary = read_json(primary_path, {})
    merged = read_json(merged_path, {})
    first_recovery = read_json(first_recovery_path, {})
    short_root_recovery = read_json(short_root_recovery_path, {})
    official = read_json(official_path, {})
    evaluator_lock = read_json(evaluator_lock_path, {})
    failure_analysis = read_json(failure_analysis_path, {})
    diagnostic_comparison = read_json(diagnostic_comparison_path, {})
    quality_probe = read_json(quality_probe_path, {})
    cross_parser = read_json(cross_parser_path, {})
    if isinstance(primary, dict) and isinstance(merged, dict) and primary:
        recovery_records = (
            short_root_recovery.get("records", [])
            if isinstance(short_root_recovery, dict)
            else []
        )
        recovery_records = (
            recovery_records if isinstance(recovery_records, list) else []
        )
        byte_identical_retries = sum(
            bool(record.get("source_sha256"))
            and record.get("source_sha256")
            == record.get("staged_source_sha256")
            and record.get("content_changed_for_retry") is False
            for record in recovery_records
            if isinstance(record, dict)
        )
        inventory = (
            official.get("prediction_inventory", {})
            if isinstance(official, dict)
            else {}
        )
        inventory = inventory if isinstance(inventory, dict) else {}
        official_metrics = (
            official.get("official_metrics")
            if isinstance(official, dict)
            else None
        )
        official_summary = (
            official.get("official_summary", {})
            if isinstance(official, dict)
            else {}
        )
        official_summary = (
            official_summary if isinstance(official_summary, dict) else {}
        )
        notebook_summary = official_summary.get("notebook_metric_summary", {})
        notebook_summary = (
            notebook_summary if isinstance(notebook_summary, dict) else {}
        )
        notebook_metrics = notebook_summary.get("metrics", {})
        notebook_metrics = (
            notebook_metrics if isinstance(notebook_metrics, dict) else {}
        )

        def official_metric(name: str, field: str = "raw") -> float | None:
            metric = notebook_metrics.get(name, {})
            if not isinstance(metric, dict):
                return None
            value = metric.get(field)
            return float(value) if isinstance(value, (int, float)) else None

        evaluator_stderr_path = (
            omnidoc_dev_root
            / "mineru-hybrid-high"
            / "official-eval"
            / "docker.stderr.log"
        )
        try:
            evaluator_stderr = evaluator_stderr_path.read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except OSError:
            evaluator_stderr = ""
        if isinstance(official_metrics, dict):
            evaluator_status = "COMPLETED"
            infrastructure_blocker = None
        elif "permission denied" in evaluator_stderr.lower():
            evaluator_status = "BLOCKED_DOCKER_PERMISSION"
            infrastructure_blocker = evaluator_stderr
        elif isinstance(official, dict) and official:
            evaluator_status = str(official.get("status") or "FAILED")
            infrastructure_blocker = evaluator_stderr or None
        else:
            evaluator_status = "NOT_RUN"
            infrastructure_blocker = None
        verified_runtime = (
            evaluator_lock.get("verified_runtime", {})
            if isinstance(evaluator_lock, dict)
            else {}
        )
        verified_runtime = (
            verified_runtime if isinstance(verified_runtime, dict) else {}
        )
        lock_policy = (
            evaluator_lock.get("policy", {})
            if isinstance(evaluator_lock, dict)
            else {}
        )
        lock_policy = lock_policy if isinstance(lock_policy, dict) else {}
        evaluator = (
            official.get("evaluator", {})
            if isinstance(official, dict)
            else {}
        )
        evaluator = evaluator if isinstance(evaluator, dict) else {}
        try:
            official_report_ref = str(
                official_path.relative_to(PROJECT_ROOT)
            ).replace("\\", "/")
        except ValueError:
            official_report_ref = str(official_path)
        try:
            failure_analysis_ref = str(
                failure_analysis_path.relative_to(PROJECT_ROOT)
            ).replace("\\", "/")
        except ValueError:
            failure_analysis_ref = str(failure_analysis_path)
        try:
            diagnostic_comparison_ref = str(
                diagnostic_comparison_path.relative_to(PROJECT_ROOT)
            ).replace("\\", "/")
        except ValueError:
            diagnostic_comparison_ref = str(diagnostic_comparison_path)
        try:
            quality_probe_ref = str(
                quality_probe_path.relative_to(PROJECT_ROOT)
            ).replace("\\", "/")
        except ValueError:
            quality_probe_ref = str(quality_probe_path)
        try:
            cross_parser_ref = str(
                cross_parser_path.relative_to(PROJECT_ROOT)
            ).replace("\\", "/")
        except ValueError:
            cross_parser_ref = str(cross_parser_path)
        omnidocbench_dev_baseline = {
            "status": str(merged.get("status") or "UNKNOWN"),
            "framework": primary.get("framework"),
            "version": primary.get("version"),
            "mode": primary.get("mode"),
            "split": primary.get("split"),
            "frozen_holdout_used": False,
            "conversion": {
                "primary_status": primary.get("status"),
                "expected_pages": int(
                    primary.get("expected_documents") or 0
                ),
                "primary_completed_pages": int(
                    primary.get("completed_documents") or 0
                ),
                "primary_failed_pages": int(
                    primary.get("failed_documents") or 0
                ),
                "primary_elapsed_seconds": primary.get("elapsed_seconds"),
                "merged_status": merged.get("status"),
                "merged_completed_pages": int(
                    merged.get("completed_documents") or 0
                ),
                "merged_failed_pages": int(
                    merged.get("failed_documents") or 0
                ),
                "recovery_elapsed_seconds": merged.get(
                    "recovery_elapsed_seconds"
                ),
                "total_elapsed_seconds": merged.get("elapsed_seconds"),
            },
            "recovery": {
                "first_attempt_status": first_recovery.get("status")
                if isinstance(first_recovery, dict)
                else None,
                "first_attempt_completed_pages": int(
                    first_recovery.get("completed_documents") or 0
                )
                if isinstance(first_recovery, dict)
                else 0,
                "first_attempt_failed_pages": int(
                    first_recovery.get("failed_documents") or 0
                )
                if isinstance(first_recovery, dict)
                else 0,
                "short_root_status": short_root_recovery.get("status")
                if isinstance(short_root_recovery, dict)
                else None,
                "short_root_completed_pages": int(
                    short_root_recovery.get("completed_documents") or 0
                )
                if isinstance(short_root_recovery, dict)
                else 0,
                "short_root_failed_pages": int(
                    short_root_recovery.get("failed_documents") or 0
                )
                if isinstance(short_root_recovery, dict)
                else 0,
                "byte_identical_retries": byte_identical_retries,
                "retry_count": len(recovery_records),
                "source_bytes_changed": False,
                "first_failure_retained": bool(first_recovery),
            },
            "predictions": {
                "expected_pages": int(inventory.get("expected_count") or 0),
                "present_pages": int(inventory.get("present_count") or 0),
                "missing_pages": len(inventory.get("missing") or []),
                "unexpected_pages": len(inventory.get("unexpected") or []),
                "invalid_utf8_pages": len(
                    inventory.get("invalid_utf8") or []
                ),
                "invalid_unicode_pages": len(
                    inventory.get("invalid_unicode_sentinels") or []
                ),
            },
            "official_evaluation": {
                "status": evaluator_status,
                "score_available": isinstance(official_metrics, dict),
                "official_summary": official_summary or None,
                "official_metrics": official_metrics,
                "scorecard": {
                    "overall_notebook": notebook_summary.get(
                        "overall_notebook"
                    ),
                    "text_block_edit_distance": official_metric(
                        "text_block_Edit_dist"
                    ),
                    "display_formula_cdm_percent": official_metric(
                        "display_formula_CDM", "notebook_value"
                    ),
                    "table_teds_percent": official_metric(
                        "table_TEDS", "notebook_value"
                    ),
                    "table_structure_teds_percent": official_metric(
                        "table_TEDS_structure_only", "notebook_value"
                    ),
                    "reading_order_edit_distance": official_metric(
                        "reading_order_Edit_dist"
                    ),
                    "page_denominators": official_summary.get(
                        "page_denominators", {}
                    ),
                    "evaluator_elapsed_seconds": evaluator.get(
                        "elapsed_seconds"
                    ),
                },
                "infrastructure_blocker": infrastructure_blocker,
                "image": evaluator.get("image"),
                "config_sha256": evaluator.get("config_sha256"),
                "runtime_lock_status": evaluator_lock.get("status")
                if isinstance(evaluator_lock, dict)
                else None,
                "official_unit_tests_passed": int(
                    verified_runtime.get("official_unit_tests_passed") or 0
                ),
                "official_unit_tests_failed": int(
                    verified_runtime.get("official_unit_tests_failed") or 0
                ),
                "cdm_smoke_passed": bool(
                    verified_runtime.get("cdm_smoke_passed")
                ),
                "teds_smoke_passed": bool(
                    verified_runtime.get("teds_smoke_passed")
                ),
                "missing_predictions_score_as_empty": bool(
                    lock_policy.get("missing_predictions_score_as_empty_pages")
                ),
                "legacy_docker_permission_failure_retained": (
                    legacy_official_path.exists()
                    and official_path != legacy_official_path
                ),
            },
            "failure_analysis": {
                "status": failure_analysis.get("status"),
                "normalization_audit": failure_analysis.get(
                    "normalization_audit", {}
                ),
                "priority_pages": failure_analysis.get(
                    "priority_pages", []
                )[:8],
                "groups": failure_analysis.get("groups", {}),
                "report": (
                    failure_analysis_ref
                    if failure_analysis_path.exists()
                    else None
                ),
                "claim_boundary": failure_analysis.get("claim_boundary"),
            }
            if isinstance(failure_analysis, dict) and failure_analysis
            else None,
            "diagnostic_comparison": {
                "status": diagnostic_comparison.get("status"),
                "case": diagnostic_comparison.get("case"),
                "page_count": int(
                    diagnostic_comparison.get("page_count") or 0
                ),
                "methods": diagnostic_comparison.get("methods", {}),
                "development_subset_leader": diagnostic_comparison.get(
                    "development_subset_leader"
                ),
                "docling_minus_mineru": diagnostic_comparison.get(
                    "docling_minus_mineru", {}
                ),
                "security": diagnostic_comparison.get("security", {}),
                "report": (
                    diagnostic_comparison_ref
                    if diagnostic_comparison_path.exists()
                    else None
                ),
                "claim_boundary": diagnostic_comparison.get(
                    "claim_boundary"
                ),
            }
            if (
                isinstance(diagnostic_comparison, dict)
                and diagnostic_comparison
            )
            else None,
            "quality_probe": {
                "status": quality_probe.get("status"),
                "page_count": int(quality_probe.get("page_count") or 0),
                "probe_contract": quality_probe.get("probe_contract", {}),
                "development_evaluation": quality_probe.get(
                    "development_evaluation", {}
                ),
                "routing_preview": quality_probe.get("routing_preview", {}),
                "report": (
                    quality_probe_ref if quality_probe_path.exists() else None
                ),
                "claim_boundary": quality_probe.get("claim_boundary"),
            }
            if isinstance(quality_probe, dict) and quality_probe
            else None,
            "cross_parser_complementarity": {
                "status": cross_parser.get("status"),
                "page_count": int(cross_parser.get("page_count") or 0),
                "methods": cross_parser.get("methods", {}),
                "axis_complementarity": cross_parser.get(
                    "axis_complementarity", {}
                ),
                "page_mean_comparison": cross_parser.get(
                    "page_mean_comparison", {}
                ),
                "gold_free_router_candidate": cross_parser.get(
                    "gold_free_router_candidate", {}
                ),
                "report": (
                    cross_parser_ref if cross_parser_path.exists() else None
                ),
                "claim_boundary": cross_parser.get("claim_boundary"),
            }
            if isinstance(cross_parser, dict) and cross_parser
            else None,
            "claim_boundary": (
                "Pinned official OmniDocBench metrics cover the fixed 70-page "
                "development split. They are valid development measurements, "
                "not frozen-holdout performance and not proof of perfect "
                "conversion. The separate 50-page holdout remains unused."
                if isinstance(official_metrics, dict)
                else
                "70/70 conversion completion and clean prediction inventory "
                "are operational completeness checks, not an accuracy score. "
                "No OmniDocBench score may be claimed until the pinned "
                "official evaluator produces official metrics."
            ),
            "report": official_report_ref if official_path.exists() else None,
            "updated_at": datetime.fromtimestamp(
                merged_path.stat().st_mtime, UTC
            ).isoformat()
            if merged_path.exists()
            else None,
        }
    candidates = registry.get("candidates")
    candidates = candidates if isinstance(candidates, list) else []
    corpora: list[dict[str, Any]] = []
    subset = read_json(OMNIDOC_SUBSET, {})
    inventory = read_json(OMNIDOC_PDF_INVENTORY, {})
    if isinstance(subset, dict):
        selection = subset.get("selection")
        selection = selection if isinstance(selection, dict) else {}
        coverage = subset.get("coverage")
        coverage = coverage if isinstance(coverage, dict) else {}
        all_coverage = coverage.get("all")
        all_coverage = all_coverage if isinstance(all_coverage, dict) else {}
        dataset = subset.get("dataset")
        dataset = dataset if isinstance(dataset, dict) else {}

        def coverage_group(prefix: str) -> dict[str, int]:
            return {
                str(key).split(":", 1)[1]: int(value)
                for key, value in all_coverage.items()
                if str(key).startswith(prefix + ":")
                and isinstance(value, int)
            }

        pixel_audit = (
            inventory.get("embedded_pixel_audit", {})
            if isinstance(inventory, dict)
            else {}
        )
        poppler_audit = (
            inventory.get("poppler_compatibility_audit", {})
            if isinstance(inventory, dict)
            else {}
        )
        corpora.append(
            {
                "id": "omnidocbench-v1.7-frozen-120",
                "benchmark_type": "page-structure",
                "name": dataset.get("name", "opendatalab/OmniDocBench"),
                "release": dataset.get("release"),
                "revision": dataset.get("revision"),
                "source": dataset.get("source"),
                "license_note": dataset.get("license_note"),
                "page_count": selection.get("count"),
                "dev_count": selection.get("dev_count"),
                "holdout_count": selection.get("holdout_count"),
                "holdout_ids_sha256": selection.get("holdout_ids_sha256"),
                "split_policy": selection.get("split_policy"),
                "coverage": {
                    "sources": coverage_group("source"),
                    "languages": coverage_group("language"),
                    "layouts": coverage_group("layout"),
                    "hard_subsets": coverage_group("subset"),
                    "specials": coverage_group("special"),
                    "content": coverage_group("content"),
                },
                "download_complete": (
                    isinstance(inventory, dict)
                    and inventory.get("page_count") == selection.get("count")
                ),
                "embedded_pixel_audit_count": (
                    pixel_audit.get("count")
                    if isinstance(pixel_audit, dict)
                    else 0
                ),
                "poppler_compatibility_audit_count": (
                    poppler_audit.get("count")
                    if isinstance(poppler_audit, dict)
                    else 0
                ),
            }
        )
    olmocr_subset = read_json(OLMOCR_SUBSET, {})
    olmocr_dev_inventory = read_json(OLMOCR_DEV_INVENTORY, {})
    olmocr_holdout_inventory = read_json(OLMOCR_HOLDOUT_INVENTORY, {})
    if isinstance(olmocr_subset, dict):
        selection = olmocr_subset.get("selection")
        selection = selection if isinstance(selection, dict) else {}
        dataset = olmocr_subset.get("dataset")
        dataset = dataset if isinstance(dataset, dict) else {}
        categories = olmocr_subset.get("categories")
        categories = categories if isinstance(categories, dict) else {}
        items = olmocr_subset.get("items")
        items = items if isinstance(items, list) else []
        test_type_counts: dict[str, int] = {}
        verified_test_count = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            verified_test_count += int(item.get("verified_test_count") or 0)
            type_counts = item.get("type_counts")
            if not isinstance(type_counts, dict):
                continue
            for name, count in type_counts.items():
                if isinstance(count, int):
                    test_type_counts[str(name)] = (
                        test_type_counts.get(str(name), 0) + count
                    )
        dev_download_count = (
            int(olmocr_dev_inventory.get("count") or 0)
            if isinstance(olmocr_dev_inventory, dict)
            else 0
        )
        holdout_download_count = (
            int(olmocr_holdout_inventory.get("count") or 0)
            if isinstance(olmocr_holdout_inventory, dict)
            else 0
        )
        corpora.append(
            {
                "id": "olmocr-bench-frozen-21",
                "benchmark_type": "fact-tests",
                "name": dataset.get("name", "allenai/olmOCR-bench"),
                "revision": dataset.get("revision"),
                "source": dataset.get("source"),
                "license_note": dataset.get("license_note"),
                "page_count": selection.get("count"),
                "dev_count": selection.get("dev_count"),
                "holdout_count": selection.get("holdout_count"),
                "holdout_ids_sha256": selection.get("holdout_ids_sha256"),
                "split_policy": selection.get("policy"),
                "test_count": sum(
                    int(item.get("test_count") or 0)
                    for item in items
                    if isinstance(item, dict)
                ),
                "verified_test_count": verified_test_count,
                "coverage": {
                    "categories": {
                        str(name): int(value.get("selected_pdfs") or 0)
                        for name, value in categories.items()
                        if isinstance(value, dict)
                    },
                    "test_types": test_type_counts,
                },
                "download_complete": (
                    dev_download_count == selection.get("dev_count")
                    and holdout_download_count
                    == selection.get("holdout_count")
                ),
                "file_integrity_audit_count": (
                    dev_download_count + holdout_download_count
                ),
            }
        )

    # Publish standard reference terminology while preserving the historical
    # evidence keys used by older reports and clients.
    source_reference_audit = (
        dict(source_gold_audit) if isinstance(source_gold_audit, dict) else {}
    )
    if source_reference_audit:
        reference_summary = dict(source_reference_audit.get("summary") or {})
        reference_summary.setdefault(
            "reference_annotation_error",
            reference_summary.get("gold_error", 0),
        )
        reference_summary.setdefault(
            "mixed_reference_and_model_error",
            reference_summary.get("mixed_gold_and_model_error", 0),
        )
        source_reference_audit["summary"] = reference_summary
        reference_items = []
        for item in source_reference_audit.get("items", []):
            if not isinstance(item, dict):
                continue
            normalized_item = dict(item)
            normalized_item.setdefault(
                "reference_expectation",
                normalized_item.get("gold_expectation", ""),
            )
            reference_items.append(normalized_item)
        source_reference_audit["items"] = reference_items
    if isinstance(pdf_richtext_solution, dict):
        legacy_crossdomain = pdf_richtext_solution.get(
            "real_crossdomain_human_gold"
        )
        if legacy_crossdomain is not None:
            pdf_richtext_solution.setdefault(
                "real_crossdomain_reference", legacy_crossdomain
            )
    if isinstance(omnidocbench_dev_baseline, dict):
        complementarity = omnidocbench_dev_baseline.get(
            "cross_parser_complementarity"
        )
        if isinstance(complementarity, dict):
            legacy_router = complementarity.get("gold_free_router_candidate")
            if legacy_router is not None:
                complementarity.setdefault(
                    "reference_free_router_candidate", legacy_router
                )

    public_tool_ranking = rank_candidates(candidates, group=PUBLIC_TOOL)
    local_pipeline_ranking = rank_candidates(candidates, group=LOCAL_PIPELINE)

    return {
        "updated_at": registry.get("updated_at"),
        "hardware_profile": registry.get("hardware_profile", {}),
        "selection_rules": registry.get("selection_rules", {}),
        "candidates": candidates,
        "candidate_count": len(candidates),
        # ``top20`` is now the public-tool/model view.  Keep the local
        # pipeline view separate so a self-authored workflow cannot outrank
        # an upstream model or framework.
        "top20": public_tool_ranking,
        "top20_public_tools": public_tool_ranking,
        "top20_local_pipelines": local_pipeline_ranking,
        "official_omnidocbench_sets": official_omnidocbench_sets(),
        "linear_algebra_reference": linear_algebra_reference,
        "exploration_runs": exploration_runs,
        "fact_benchmarks": fact_benchmarks,
        "fact_benchmarks_incomplete": fact_benchmarks_incomplete,
        "fact_comparison": fact_comparison,
        "richtext_visual_audit": richtext_visual_audit,
        "source_gold_audit": source_gold_audit,
        "source_reference_audit": source_reference_audit,
        "sample_coverage_gap": sample_coverage_gap,
        "synthetic_challenge_suite": synthetic_challenge_suite,
        "synthetic_tool_comparison": synthetic_tool_comparison,
        "evaluation_readiness": evaluation_readiness,
        "pdf_richtext_solution": pdf_richtext_solution,
        "omnidocbench_dev_baseline": omnidocbench_dev_baseline,
        "corpora": corpora,
    }


def gpu_snapshot() -> dict[str, Any]:
    command = [
        "nvidia-smi",
        "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu,driver_version",
        "--format=csv,noheader,nounits",
    ]
    try:
        process = subprocess.run(
            command, capture_output=True, text=True, timeout=5, check=True
        )
        values = [item.strip() for item in process.stdout.splitlines()[0].split(",")]
        total, used = int(values[1]), int(values[2])
        return {
            "available": True,
            "name": values[0],
            "memory_total_mib": total,
            "memory_used_mib": used,
            "memory_free_mib": total - used,
            "utilization_percent": int(values[3]),
            "temperature_c": int(values[4]),
            "driver": values[5],
        }
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"available": False}


def upgrade_report() -> dict[str, Any]:
    report_path = BENCHMARK_REPORTS / "framework-version-check.json"
    report = read_json(report_path, {})
    comparisons = []
    if BENCHMARK_REPORTS.exists():
        for path in BENCHMARK_REPORTS.glob("**/comparison.json"):
            comparisons.append(
                {
                    "path": str(path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
                    "updated_at": datetime.fromtimestamp(
                        path.stat().st_mtime, UTC
                    ).isoformat(),
                    "report": read_json(path, {}),
                }
            )
    return {
        "version_check": report,
        "comparisons": sorted(
            comparisons, key=lambda item: item["updated_at"], reverse=True
        )[:20],
        "policy": {
            "automatic_promotion": False,
            "baseline_preserved": True,
            "prerelease_opt_in": True,
        },
    }


class LocalJobRunner:
    def __init__(self, store: LocalJobStore) -> None:
        self.store = store
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.processes: dict[str, subprocess.Popen[Any]] = {}
        self.process_lock = threading.Lock()

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self._loop, name="falconest-local-runner", daemon=True
        )
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def cancel(self, job_id: str) -> None:
        with self.process_lock:
            process = self.processes.get(job_id)
        if process and process.poll() is None:
            process.terminate()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            job = self.store.claim_next()
            if not job:
                self.stop_event.wait(1)
                continue
            self._run(job)

    def _run(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        run_dir = RUNS_ROOT / job_id
        log_dir = OPERATIONS_ROOT / "data" / "admin" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        command = [
            sys.executable,
            "-m",
            "pipeline.cli",
            "convert",
            "--framework",
            job["framework"],
            "--mode",
            job["mode"],
            "--input",
            job["source_path"],
            "--output-root",
            str(RUNS_ROOT),
            "--run-id",
            job_id,
        ]
        if job.get("framework_version"):
            command[6:6] = ["--version", job["framework_version"]]
        env = os.environ.copy()
        env.update(
            {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "DOCLING_ENABLE_REMOTE_SERVICES": "0",
            }
        )
        try:
            self.store.update(
                job_id,
                stage="RUNNING",
                percent=10,
                run_dir=run_dir,
                event="PROCESS_STARTING",
            )
            with (log_dir / f"{job_id}.stdout.log").open(
                "w", encoding="utf-8"
            ) as stdout, (log_dir / f"{job_id}.stderr.log").open(
                "w", encoding="utf-8"
            ) as stderr:
                process = subprocess.Popen(
                    command,
                    cwd=PROJECT_ROOT,
                    env=env,
                    stdout=stdout,
                    stderr=stderr,
                    text=True,
                )
                with self.process_lock:
                    self.processes[job_id] = process
                self.store.update(job_id, process_id=process.pid)
                last_update = 0.0
                while process.poll() is None:
                    if self.store.cancellation_requested(job_id):
                        process.terminate()
                        break
                    if time.monotonic() - last_update > 10:
                        self.store.update(
                            job_id, stage="RUNNING", percent=45
                        )
                        last_update = time.monotonic()
                    time.sleep(1)
                code = process.wait(timeout=15)
            with self.process_lock:
                self.processes.pop(job_id, None)
            if self.store.cancellation_requested(job_id):
                return
            run = read_json(run_dir / "run.json", {})
            if code != 0:
                raise RuntimeError(
                    run.get("error") or f"转换进程退出码为 {code}"
                )
            final_status = (
                "NEEDS_REVIEW"
                if run.get("status") == "NEEDS_REVIEW"
                else "SUCCEEDED"
            )
            self.store.update(
                job_id,
                status=final_status,
                stage=final_status,
                percent=100,
                finished=True,
                event="COMPLETED",
            )
        except Exception as exc:
            with self.process_lock:
                self.processes.pop(job_id, None)
            if not self.store.cancellation_requested(job_id):
                self.store.update(
                    job_id,
                    status="FAILED",
                    stage="FAILED",
                    percent=0,
                    error=f"{type(exc).__name__}: {exc}",
                    finished=True,
                    event="FAILED",
                )


def disk_snapshot() -> dict[str, Any]:
    usage = shutil.disk_usage(PROJECT_ROOT)
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
    }
