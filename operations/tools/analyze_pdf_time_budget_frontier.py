from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROFILE_SPECS = {
    "opendataloader-fast": (
        "olmocr-dev-opendataloader-2.5.0-local-fast-20260729.json",
        "olmocr-dev-20260729/opendataloader-pdf-local-fast/experiment.json",
    ),
    "paddleocr-vl-vllm": (
        "olmocr-dev-paddleocr-vl-3.7.0-paddle-vl-vllm-20260730.json",
        "olmocr-dev-20260730/paddleocr-vl-paddle-vl-vllm/experiment.json",
    ),
    "infinity-parser2": (
        "olmocr-dev-infinity-parser2-flash-cfddc4106b0a-transformers-doc2json-fp16-p8388608-20260729.json",
        "olmocr-dev-20260729/infinity-parser2-flash-doc2json-p8388608/experiment.json",
    ),
    "mineru-hybrid-high": (
        "olmocr-dev-mineru-3.4.4-hybrid-high-20260729.json",
        "olmocr-dev-20260729/mineru-hybrid-high/experiment.json",
    ),
}


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _page_key(value: str) -> str:
    return value.replace("\\", "/")


def load_profile(
    project_root: Path,
    name: str,
    report_relative: str,
    experiment_relative: str,
) -> dict[str, Any]:
    report_path = project_root / "benchmarks" / "reports" / report_relative
    experiment_path = project_root / "benchmarks" / "runs" / experiment_relative
    report = _read_json(report_path)
    experiment = _read_json(experiment_path)
    results_by_page: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in report.get("results", []):
        if isinstance(item, dict) and item.get("pdf"):
            results_by_page[_page_key(str(item["pdf"]))].append(item)
    time_by_filename = {
        Path(str(item["source"])).name: float(item.get("elapsed_seconds") or 0)
        for item in experiment.get("records", [])
        if isinstance(item, dict) and item.get("source")
    }
    page_seconds = {
        page: time_by_filename[Path(page).name]
        for page in results_by_page
    }
    wall_seconds = float(experiment.get("elapsed_seconds") or 0)
    measured_pages = len(results_by_page)
    return {
        "name": name,
        "report_path": str(report_path.relative_to(project_root)).replace("\\", "/"),
        "report_sha256": _sha256(report_path),
        "experiment_path": str(experiment_path.relative_to(project_root)).replace("\\", "/"),
        "experiment_sha256": _sha256(experiment_path),
        "framework": experiment.get("framework"),
        "version": experiment.get("version"),
        "mode": experiment.get("mode"),
        "passed": int(report.get("summary", {}).get("passed") or 0),
        "total": int(report.get("summary", {}).get("total_tests") or 0),
        "score": float(report.get("summary", {}).get("score") or 0),
        "measured_pages": measured_pages,
        "wall_seconds": wall_seconds,
        "extrapolated_seconds_per_100_pages": (
            wall_seconds / measured_pages * 100 if measured_pages else None
        ),
        "startup_overhead_seconds": max(0.0, wall_seconds - sum(page_seconds.values())),
        "page_seconds": page_seconds,
        "passed_ids_by_page": {
            page: {str(item["id"]) for item in items if item.get("passed")}
            for page, items in results_by_page.items()
        },
        "fact_ids_by_page": {
            page: {str(item["id"]) for item in items}
            for page, items in results_by_page.items()
        },
    }


def load_actual_throughput(
    project_root: Path,
    run_relative: str,
    *,
    budget_seconds: float,
    cold_start_seconds: float,
) -> dict[str, Any]:
    run_dir = project_root / run_relative
    run_path = run_dir / "run.json"
    validation_path = run_dir / "validation" / "report.json"
    run = _read_json(run_path)
    validation = _read_json(validation_path)
    elapsed = float(run.get("elapsed_seconds") or 0)
    source_pages = int(validation.get("source", {}).get("page_count") or 0)
    represented_pages = int(
        validation.get("metrics", {}).get("represented_page_count") or 0
    )
    if run.get("status") != "COMPLETED":
        raise ValueError(f"Actual throughput run is not complete: {run_path}")
    if source_pages != 100 or represented_pages != 100:
        raise ValueError(
            "Actual throughput evidence must represent exactly 100/100 pages: "
            f"source={source_pages}, represented={represented_pages}"
        )
    cold_total = elapsed + cold_start_seconds
    checks = validation.get("checks", [])
    return {
        "case": "linear-algebra-strang-100p",
        "run_path": str(run_path.relative_to(project_root)).replace("\\", "/"),
        "run_sha256": _sha256(run_path),
        "validation_path": str(validation_path.relative_to(project_root)).replace(
            "\\", "/"
        ),
        "validation_sha256": _sha256(validation_path),
        "source_sha256": run.get("source_sha256"),
        "source_pages": source_pages,
        "represented_pages": represented_pages,
        "warm_service_seconds_per_100_pages": elapsed,
        "cold_start_observed_seconds": cold_start_seconds,
        "cold_start_plus_conversion_seconds": cold_total,
        "strict_budget_seconds": budget_seconds,
        "within_budget_warm": elapsed < budget_seconds,
        "within_budget_including_cold_start": cold_total < budget_seconds,
        "budget_margin_including_cold_start_seconds": budget_seconds - cold_total,
        "validation_summary": validation.get("summary", {}),
        "metrics": {
            key: validation.get("metrics", {}).get(key)
            for key in (
                "block_count",
                "formula_count",
                "formula_structural_failures",
                "katex_pass_rate",
                "table_count",
                "table_structure_coverage",
                "image_count",
                "image_description_coverage",
                "natural_language_coverage",
                "natural_language_review_rate",
            )
        },
        "replacement_characters": next(
            (
                item.get("detail")
                for item in checks
                if item.get("name") == "replacement_characters"
            ),
            None,
        ),
        "nonpass_checks": [
            item for item in checks if isinstance(item, dict) and item.get("status") != "PASS"
        ],
        "verification_scope": (
            "Actual end-to-end throughput, page completeness, artifacts, structure, "
            "formula rendering, and UTF-8 checks. Accuracy remains measured on the "
            "separate human-verified Gold suite."
        ),
    }
def optimize_page_routes(
    profiles: list[dict[str, Any]],
    budget_seconds: float,
    *,
    allow_fact_union: bool,
) -> dict[str, Any]:
    pages = list(profiles[0]["fact_ids_by_page"])
    for profile in profiles[1:]:
        if set(profile["fact_ids_by_page"]) != set(pages):
            raise ValueError("Profiles do not cover the same pages")
    scale = 10
    budget_ticks = math.floor(budget_seconds * scale)
    states: dict[tuple[int, int], tuple[int, list[dict[str, Any]]]] = {
        (0, 0): (0, [])
    }
    profile_count = len(profiles)
    subsets = (
        list(range(1, 1 << profile_count))
        if allow_fact_union
        else [1 << index for index in range(profile_count)]
    )
    for page in pages:
        next_states: dict[
            tuple[int, int], tuple[int, list[dict[str, Any]]]
        ] = {}
        for (ticks, used_mask), (score, choices) in states.items():
            for subset in subsets:
                selected = [
                    (index, profiles[index])
                    for index in range(profile_count)
                    if subset & (1 << index)
                ]
                seconds = sum(
                    float(profile["page_seconds"][page])
                    for _, profile in selected
                )
                seconds += sum(
                    float(profile["startup_overhead_seconds"])
                    for index, profile in selected
                    if not used_mask & (1 << index)
                )
                next_ticks = ticks + math.ceil(seconds * scale)
                if next_ticks > budget_ticks:
                    continue
                passed_ids = set().union(
                    *(profile["passed_ids_by_page"][page] for _, profile in selected)
                )
                next_score = score + len(passed_ids)
                next_mask = used_mask | subset
                key = (next_ticks, next_mask)
                candidate = (
                    next_score,
                    choices
                    + [
                        {
                            "page": page,
                            "profiles": [profile["name"] for _, profile in selected],
                            "oracle_passed": len(passed_ids),
                            "page_seconds_plus_first_use_overhead": seconds,
                        }
                    ],
                )
                current = next_states.get(key)
                if current is None or candidate[0] > current[0]:
                    next_states[key] = candidate
        # Retain a compact Pareto frontier for each used-tool mask.
        states = {}
        best_score_by_mask: dict[int, int] = defaultdict(lambda: -1)
        for (ticks, mask), value in sorted(next_states.items()):
            if value[0] > best_score_by_mask[mask]:
                states[(ticks, mask)] = value
                best_score_by_mask[mask] = value[0]
    if not states:
        raise ValueError("No route fits the supplied time budget")
    (ticks, mask), (score, choices) = max(
        states.items(),
        key=lambda item: (item[1][0], -item[0][0]),
    )
    return {
        "kind": "fact-union-oracle" if allow_fact_union else "single-output-page-oracle",
        "passed": score,
        "total": sum(len(ids) for ids in profiles[0]["fact_ids_by_page"].values()),
        "seconds": ticks / scale,
        "seconds_per_100_pages": ticks / scale / len(pages) * 100,
        "profiles_used": [
            profile["name"]
            for index, profile in enumerate(profiles)
            if mask & (1 << index)
        ],
        "choices": choices,
        "gold_used_for_route_optimization": True,
        "deployable": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyze measured PDF accuracy versus a strict per-100-page budget."
    )
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget-seconds-per-100-pages", type=float, default=1800)
    args = parser.parse_args()
    project_root = args.project_root.resolve()
    profiles = [
        load_profile(project_root, name, report, experiment)
        for name, (report, experiment) in PROFILE_SPECS.items()
    ]
    measured_pages = profiles[0]["measured_pages"]
    measured_budget = args.budget_seconds_per_100_pages * measured_pages / 100
    public_profiles = [
        {
            key: value
            for key, value in profile.items()
            if key not in {"page_seconds", "passed_ids_by_page", "fact_ids_by_page"}
        }
        | {
            "within_extrapolated_budget": bool(
                profile["extrapolated_seconds_per_100_pages"]
                < args.budget_seconds_per_100_pages
            )
        }
        for profile in profiles
    ]
    service_manifest = _read_json(
        project_root
        / "frameworks"
        / "paddleocr-vl"
        / "versions"
        / "3.7.0"
        / "manifest.json"
    )
    service_config = service_manifest.get("vllm_service", {})
    actual_throughput = load_actual_throughput(
        project_root,
        (
            "benchmarks/runs/paddle-vllm-045-100p-20260803/"
            "linear-algebra-strang-100p"
        ),
        budget_seconds=args.budget_seconds_per_100_pages,
        cold_start_seconds=float(
            service_config.get("cold_start_observed_seconds") or 0
        ),
    )
    for profile in public_profiles:
        if profile["name"] == "paddleocr-vl-vllm":
            profile["actual_100_page_evidence"] = actual_throughput
    best_report = project_root / "benchmarks" / "reports" / (
        "olmocr-dev-falconest-fusion-1.3-continuation-punctuation-v4-20260801.json"
    )
    source_experiment = project_root / "benchmarks" / "runs" / (
        "olmocr-dev-20260730/table-structure-repair-v2-full/experiment.json"
    )
    crop_experiment = project_root / "benchmarks" / "runs" / (
        "olmocr-dev-20260730/glm-ocr-formula-crops-5-pg174-all/experiment.json"
    )
    best = _read_json(best_report)
    source = _read_json(source_experiment)
    crop = _read_json(crop_experiment)
    fusion_seconds = float(source.get("elapsed_seconds") or 0) + float(
        crop.get("elapsed_seconds") or 0
    )
    failed_run_path = project_root / "benchmarks" / "runs" / (
        "paddle-vllm-065-100p-20260801/linear-algebra-strang-100p/run.json"
    )
    failed_run = _read_json(failed_run_path)
    failed_raw = failed_run_path.parent / "raw"
    failed_completed_pages = len(list(failed_raw.glob("source_*_res.json")))
    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "created_at": datetime.now(UTC).isoformat(),
        "benchmark": {
            "name": "olmOCR-bench fixed development subset",
            "pages": measured_pages,
            "facts": int(best.get("summary", {}).get("total_tests") or 0),
            "holdout_used": False,
        },
        "budget": {
            "strict_less_than_seconds_per_100_pages": args.budget_seconds_per_100_pages,
            "equivalent_seconds_for_measured_pages": measured_budget,
        },
        "profiles": public_profiles,
        "actual_100_page_throughput": actual_throughput,
        "resource_isolation_experiment": {
            "failed_profile": {
                "gpu_memory_utilization": 0.65,
                "status": failed_run.get("status"),
                "hard_timeout_seconds": args.budget_seconds_per_100_pages,
                "completed_page_artifacts": failed_completed_pages,
                "run_path": str(failed_run_path.relative_to(project_root)).replace(
                    "\\", "/"
                ),
                "run_sha256": _sha256(failed_run_path),
            },
            "passing_profile": {
                "gpu_memory_utilization": service_config.get(
                    "gpu_memory_utilization"
                ),
                "max_model_len": service_config.get("max_model_len"),
                "max_num_seqs": service_config.get("max_num_seqs"),
                "actual_100_page_seconds": actual_throughput[
                    "warm_service_seconds_per_100_pages"
                ],
                "represented_pages": actual_throughput["represented_pages"],
            },
            "interpretation": (
                "The model and decoding task were unchanged. Lowering the vLLM KV "
                "reservation left VRAM for Paddle CV/layout on the shared GPU and "
                "removed the post-batch stall."
            ),
        },
        "best_observed_accuracy": {
            "profile": "falconest-fusion-1.3-continuation-punctuation",
            "passed": int(best.get("summary", {}).get("passed") or 0),
            "total": int(best.get("summary", {}).get("total_tests") or 0),
            "score": float(best.get("summary", {}).get("score") or 0),
            "measured_pages": measured_pages,
            "required_inference_seconds": fusion_seconds,
            "extrapolated_seconds_per_100_pages": fusion_seconds / measured_pages * 100,
            "within_extrapolated_budget": fusion_seconds / measured_pages * 100
            < args.budget_seconds_per_100_pages,
            "report": str(best_report.relative_to(project_root)).replace("\\", "/"),
            "report_sha256": _sha256(best_report),
        },
        "best_observed_budget_compliant_single_profile": max(
            (
                profile
                for profile in public_profiles
                if profile["within_extrapolated_budget"]
            ),
            key=lambda profile: profile["passed"],
        ),
        "diagnostic_oracles": [
            optimize_page_routes(profiles, measured_budget, allow_fact_union=False),
            optimize_page_routes(profiles, measured_budget, allow_fact_union=True),
        ],
        "claim_boundary": (
            "Accuracy scores use a fixed 14-page human-verified development Gold suite. "
            "The Paddle budget claim additionally has a separate actual 100-page "
            "continuous-document run; that throughput case has no transcription Gold "
            "and therefore proves speed and completeness, not accuracy. Oracle routes "
            "use development Gold and are nondeployable. The 177/191 accuracy leader "
            "still exceeds the strict time budget."
        ),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({
        "output": str(output),
        "accuracy_leader": result["best_observed_accuracy"],
        "budget_leader": result["best_observed_budget_compliant_single_profile"]["name"],
        "oracle_scores": [item["passed"] for item in result["diagnostic_oracles"]],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
