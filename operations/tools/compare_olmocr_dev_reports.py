from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_PROFILES = (
    (
        "opendataloader-fast",
        "benchmarks/reports/olmocr-dev-opendataloader-2.5.0-local-fast-20260729.json",
        "benchmarks/runs/olmocr-dev-20260729/opendataloader-pdf-local-fast/experiment.json",
    ),
    (
        "opendataloader-cluster",
        "benchmarks/reports/olmocr-dev-opendataloader-2.5.0-local-cluster-20260729.json",
        "benchmarks/runs/olmocr-dev-20260729/opendataloader-pdf-local-cluster/experiment.json",
    ),
    (
        "docling-accurate",
        "benchmarks/reports/olmocr-dev-docling-2.114.0-standard-accurate-20260729.json",
        "benchmarks/runs/olmocr-dev-20260729/docling-standard-accurate/experiment.json",
    ),
    (
        "mineru-hybrid",
        "benchmarks/reports/olmocr-dev-mineru-3.4.4-hybrid-high-20260729.json",
        "benchmarks/runs/olmocr-dev-20260729/mineru-hybrid-high/experiment.json",
    ),
    (
        "infinity-parser2-flash",
        "benchmarks/reports/olmocr-dev-infinity-parser2-flash-cfddc4106b0a-transformers-doc2json-fp16-p8388608-20260729.json",
        "benchmarks/runs/olmocr-dev-20260729/infinity-parser2-flash-doc2json-p8388608/experiment.json",
    ),
    (
        "falconest-infinity-syntax-repair",
        "benchmarks/reports/olmocr-dev-falconest-fusion-1.1-conservative-katex-syntax-repair-v2-20260730.json",
        "benchmarks/runs/olmocr-dev-20260730/formula-syntax-repair-v2/experiment.json",
    ),
    (
        "falconest-infinity-table-structure-repair",
        "benchmarks/reports/olmocr-dev-falconest-fusion-1.2-conservative-katex-table-structure-repair-v2-allchecked-20260730.json",
        "benchmarks/runs/olmocr-dev-20260730/table-structure-repair-v2-full/experiment.json",
    ),
    (
        "paddleocr-vl-1.6",
        "benchmarks/reports/olmocr-dev-paddleocr-vl-3.7.0-paddle-vl-vllm-20260730.json",
        "benchmarks/runs/olmocr-dev-20260730/paddleocr-vl-paddle-vl-vllm/experiment.json",
    ),
)


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _group_score(
    results: Iterable[dict[str, Any]], key: str
) -> dict[str, dict[str, float | int]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        buckets[str(result[key])].append(result)
    return {
        name: {
            "total": len(items),
            "passed": sum(bool(item["passed"]) for item in items),
            "score": sum(bool(item["passed"]) for item in items) / len(items),
        }
        for name, items in sorted(buckets.items())
    }


def _output_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): _sha256(path)
        for path in sorted(root.rglob("*.md"))
    }


def build_comparison(project_root: Path) -> dict[str, Any]:
    loaded: dict[str, dict[str, Any]] = {}
    all_ids: set[str] | None = None

    for name, report_rel, experiment_rel in DEFAULT_PROFILES:
        report_path = project_root / report_rel
        experiment_path = project_root / experiment_rel
        report = _read_json(report_path)
        experiment = _read_json(experiment_path)
        results_by_id = {str(item["id"]): item for item in report["results"]}

        if len(results_by_id) != len(report["results"]):
            raise ValueError(f"Duplicate result IDs in {report_path}")
        if report["summary"]["evaluation_error_count"] != 0:
            raise ValueError(f"Evaluation errors make {report_path} ineligible")
        if report["summary"]["missing_page_count"] != 0:
            raise ValueError(f"Missing pages make {report_path} ineligible")
        if report["summary"]["invalid_utf8_page_count"] != 0:
            raise ValueError(f"Invalid UTF-8 makes {report_path} ineligible")
        if report["summary"]["total_tests"] != len(results_by_id):
            raise ValueError(f"Summary/result count mismatch in {report_path}")

        profile_ids = set(results_by_id)
        if all_ids is None:
            all_ids = profile_ids
        elif profile_ids != all_ids:
            raise ValueError(f"Test ID universe differs in {report_path}")

        loaded[name] = {
            "report_path": report_rel,
            "experiment_path": experiment_rel,
            "report_sha256": _sha256(report_path),
            "experiment_sha256": _sha256(experiment_path),
            "report": report,
            "experiment": experiment,
            "results": results_by_id,
        }

    assert all_ids is not None
    profile_names = list(loaded)
    passes = {
        name: {
            result_id
            for result_id, result in profile["results"].items()
            if result["passed"]
        }
        for name, profile in loaded.items()
    }

    profiles: list[dict[str, Any]] = []
    for name, profile in loaded.items():
        report = profile["report"]
        experiment = profile["experiment"]
        summary = report["summary"]
        profiles.append(
            {
                "name": name,
                "framework": report["conversion_profile"]["framework"],
                "version": report["conversion_profile"]["version"],
                "mode": report["conversion_profile"]["mode"],
                "report": profile["report_path"],
                "report_sha256": profile["report_sha256"],
                "experiment": profile["experiment_path"],
                "experiment_sha256": profile["experiment_sha256"],
                "expected_pages": summary["expected_pages"],
                "present_pages": summary["present_pages"],
                "missing_pages": summary["missing_page_count"],
                "invalid_utf8_pages": summary["invalid_utf8_page_count"],
                "evaluation_errors": summary["evaluation_error_count"],
                "total_tests": summary["total_tests"],
                "passed": summary["passed"],
                "score": summary["score"],
                "verified_score": summary["verified"]["score"],
                "by_test_type": summary["by_test_type"],
                "by_category": summary["by_category"],
                "elapsed_seconds": experiment["elapsed_seconds"],
                "mean_seconds_per_page": experiment["elapsed_seconds"]
                / experiment["expected_documents"],
                "completed_documents": experiment["completed_documents"],
                "failed_documents": experiment["failed_documents"],
            }
        )

    diagnostic_names = [
        "opendataloader-fast",
        "docling-accurate",
        "mineru-hybrid",
        "infinity-parser2-flash",
        "falconest-infinity-syntax-repair",
        "falconest-infinity-table-structure-repair",
        "paddleocr-vl-1.6",
    ]
    diagnostic_passes = [passes[name] for name in diagnostic_names]
    oracle_pass_ids = set().union(*diagnostic_passes)
    oracle_results = [
        {
            **loaded[diagnostic_names[0]]["results"][result_id],
            "passed": result_id in oracle_pass_ids,
        }
        for result_id in sorted(all_ids)
    ]

    def describe_result(result_id: str) -> dict[str, Any]:
        source = loaded[diagnostic_names[0]]["results"][result_id]
        return {
            "id": result_id,
            "pdf_id": source.get("pdf_id"),
            "pdf": source.get("pdf"),
            "category": source.get("category"),
            "type": source.get("type"),
            "checked": source.get("checked"),
            "passed_profiles": [
                name for name in profile_names if result_id in passes[name]
            ],
        }

    common_failure_ids = sorted(all_ids - oracle_pass_ids)
    mineru_only_ids = sorted(
        passes["mineru-hybrid"] - passes["infinity-parser2-flash"]
    )
    infinity_only_ids = sorted(
        passes["infinity-parser2-flash"] - passes["mineru-hybrid"]
    )

    pairwise: list[dict[str, Any]] = []
    for left_index, left in enumerate(profile_names):
        for right in profile_names[left_index + 1 :]:
            intersection = passes[left] & passes[right]
            union = passes[left] | passes[right]
            pairwise.append(
                {
                    "left": left,
                    "right": right,
                    "intersection_passed": len(intersection),
                    "union_passed": len(union),
                    "jaccard": len(intersection) / len(union) if union else 1.0,
                    "left_only_passed": len(passes[left] - passes[right]),
                    "right_only_passed": len(passes[right] - passes[left]),
                }
            )

    unique_passes = {
        name: len(
            passes[name]
            - set().union(*(passes[other] for other in profile_names if other != name))
        )
        for name in profile_names
    }

    fast_root = Path(loaded["opendataloader-fast"]["report"]["outputs_root"])
    cluster_root = Path(loaded["opendataloader-cluster"]["report"]["outputs_root"])
    fast_hashes = _output_hashes(fast_root)
    cluster_hashes = _output_hashes(cluster_root)
    matching_paths = sorted(set(fast_hashes) & set(cluster_hashes))
    differing_outputs = [
        path for path in matching_paths if fast_hashes[path] != cluster_hashes[path]
    ]

    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "benchmark": {
            "name": loaded[profile_names[0]]["report"]["benchmark"]["name"],
            "dataset_revision": loaded[profile_names[0]]["report"]["benchmark"][
                "dataset_revision"
            ],
            "split": "dev",
            "expected_pages": 14,
            "total_tests": len(all_ids),
            "frozen_holdout_used": False,
        },
        "interpretation": {
            "scope": "Exact comparison of official fact-test results on the named development subset.",
            "oracle_warning": (
                "The oracle selects a passing output after reading Gold outcomes. It is "
                "a diagnostic upper bound, not a deployable router or conversion score."
            ),
            "claim_boundary": (
                "These fact tests do not measure pixel-perfect visual fidelity, image "
                "placement, typography, or arbitrary future PDFs. No universal 100% "
                "claim is supported."
            ),
        },
        "profiles": profiles,
        "pairwise_pass_complementarity": pairwise,
        "unique_passes_across_all_profiles": unique_passes,
        "failure_frontier": {
            "common_failure_count": len(common_failure_ids),
            "common_failures": [
                describe_result(result_id) for result_id in common_failure_ids
            ],
            "mineru_only_vs_infinity_count": len(mineru_only_ids),
            "mineru_only_vs_infinity": [
                describe_result(result_id) for result_id in mineru_only_ids
            ],
            "infinity_only_vs_mineru_count": len(infinity_only_ids),
            "infinity_only_vs_mineru": [
                describe_result(result_id) for result_id in infinity_only_ids
            ],
        },
        "three_tool_oracle": {
            "profiles": diagnostic_names,
            "passed": len(oracle_pass_ids),
            "failed": len(all_ids - oracle_pass_ids),
            "total": len(all_ids),
            "score": len(oracle_pass_ids) / len(all_ids),
            "by_test_type": _group_score(oracle_results, "type"),
            "by_category": _group_score(oracle_results, "category"),
        },
        "opendataloader_mode_equivalence": {
            "fact_pass_ids_equal": passes["opendataloader-fast"]
            == passes["opendataloader-cluster"],
            "fast_passed": len(passes["opendataloader-fast"]),
            "cluster_passed": len(passes["opendataloader-cluster"]),
            "fast_output_file_count": len(fast_hashes),
            "cluster_output_file_count": len(cluster_hashes),
            "matching_relative_paths": len(matching_paths),
            "byte_identical_output_count": len(matching_paths)
            - len(differing_outputs),
            "differing_outputs": differing_outputs,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare strict olmOCR-bench development reports."
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "benchmarks/reports/olmocr-dev-comparison-20260729.json"
        ),
    )
    args = parser.parse_args()
    project_root = args.project_root.resolve()
    output = args.output
    if not output.is_absolute():
        output = project_root / output
    output.parent.mkdir(parents=True, exist_ok=True)
    comparison = build_comparison(project_root)
    output.write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
