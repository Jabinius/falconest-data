from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROFILE_REPORTS = {
    "opendataloader-fast": (
        "benchmarks/reports/"
        "olmocr-dev-opendataloader-2.5.0-local-fast-20260729.json"
    ),
    "docling-accurate": (
        "benchmarks/reports/"
        "olmocr-dev-docling-2.114.0-standard-accurate-20260729.json"
    ),
    "mineru-hybrid": (
        "benchmarks/reports/"
        "olmocr-dev-mineru-3.4.4-hybrid-high-20260729.json"
    ),
    "infinity-parser2-flash": (
        "benchmarks/reports/"
        "olmocr-dev-infinity-parser2-flash-cfddc4106b0a-"
        "transformers-doc2json-fp16-p8388608-20260729.json"
    ),
}

FEATURES = (
    "file_bytes",
    "width_pt",
    "height_pt",
    "page_area_pt2",
    "embedded_text_chars",
    "embedded_word_count",
    "text_chars_per_square_inch",
    "image_count",
    "drawing_count",
    "rotation",
)


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_pdf_features(path: Path) -> dict[str, float | int]:
    import pymupdf

    document = pymupdf.open(path)
    if document.page_count != 1:
        raise ValueError(f"Expected one-page benchmark PDF: {path}")
    page = document[0]
    rectangle = page.rect
    text = page.get_text("text")
    compact_text = "".join(text.split())
    words = page.get_text("words")
    width = float(rectangle.width)
    height = float(rectangle.height)
    square_inches = (width / 72.0) * (height / 72.0)
    features: dict[str, float | int] = {
        "file_bytes": path.stat().st_size,
        "width_pt": width,
        "height_pt": height,
        "page_area_pt2": width * height,
        "embedded_text_chars": len(compact_text),
        "embedded_word_count": len(words),
        "text_chars_per_square_inch": (
            len(compact_text) / square_inches if square_inches else 0.0
        ),
        "image_count": len(page.get_images(full=True)),
        "drawing_count": len(page.get_drawings()),
        "rotation": int(page.rotation),
    }
    document.close()
    return features


def candidate_thresholds(values: list[float]) -> list[float]:
    unique = sorted(set(values))
    if not unique:
        return []
    thresholds = [unique[0] - 1.0]
    thresholds.extend(
        (left + right) / 2.0 for left, right in zip(unique, unique[1:])
    )
    thresholds.append(unique[-1] + 1.0)
    return thresholds


def choose_profile(rule: dict[str, Any], row: dict[str, Any]) -> str:
    value = float(row["features"][rule["feature"]])
    return (
        str(rule["left_profile"])
        if value <= float(rule["threshold"])
        else str(rule["right_profile"])
    )


def best_stump(
    rows: list[dict[str, Any]],
    profiles: list[str],
    seconds_per_page: dict[str, float],
) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    best_key: tuple[float, float, str, float, str, str] | None = None
    for feature in FEATURES:
        values = [float(row["features"][feature]) for row in rows]
        for threshold in candidate_thresholds(values):
            for left_profile in profiles:
                for right_profile in profiles:
                    passed = 0
                    estimated_seconds = 0.0
                    for row in rows:
                        profile = (
                            left_profile
                            if float(row["features"][feature]) <= threshold
                            else right_profile
                        )
                        passed += int(row["passed_by_profile"][profile])
                        estimated_seconds += seconds_per_page[profile]
                    key = (
                        float(passed),
                        -estimated_seconds,
                        feature,
                        -threshold,
                        left_profile,
                        right_profile,
                    )
                    if best_key is None or key > best_key:
                        best_key = key
                        best = {
                            "feature": feature,
                            "threshold": threshold,
                            "left_profile": left_profile,
                            "right_profile": right_profile,
                            "training_passed": passed,
                            "training_total": sum(
                                int(row["total_tests"]) for row in rows
                            ),
                            "estimated_seconds": estimated_seconds,
                        }
    if best is None:
        raise RuntimeError("No stump candidate was generated")
    return best


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Explore a source-feature-only page router with leave-one-out "
            "evaluation on olmOCR-bench development pages."
        )
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=Path("benchmarks/external/olmocr-bench"),
    )
    parser.add_argument(
        "--comparison",
        type=Path,
        default=Path("benchmarks/reports/olmocr-dev-comparison-20260729.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "benchmarks/reports/olmocr-dev-page-router-exploration-20260729.json"
        ),
    )
    args = parser.parse_args()

    project_root = args.project_root.resolve()
    dataset_root = (
        args.dataset_root
        if args.dataset_root.is_absolute()
        else project_root / args.dataset_root
    ).resolve()
    comparison_path = (
        args.comparison
        if args.comparison.is_absolute()
        else project_root / args.comparison
    ).resolve()
    output = (
        args.output if args.output.is_absolute() else project_root / args.output
    ).resolve()

    comparison = read_json(comparison_path)
    seconds_per_page = {
        str(item["name"]): float(item["mean_seconds_per_page"])
        for item in comparison["profiles"]
        if str(item["name"]) in PROFILE_REPORTS
    }
    profiles = list(PROFILE_REPORTS)
    if set(seconds_per_page) != set(profiles):
        raise ValueError("Comparison report is missing a required profile")

    results_by_profile: dict[str, dict[str, dict[str, Any]]] = {}
    report_hashes: dict[str, str] = {}
    page_metadata: dict[str, dict[str, str]] = {}
    total_by_page: dict[str, int] = {}
    for profile, relative_path in PROFILE_REPORTS.items():
        report_path = project_root / relative_path
        report = read_json(report_path)
        report_hashes[profile] = sha256(report_path)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for result in report["results"]:
            grouped[str(result["pdf_id"])].append(result)
            page_metadata[str(result["pdf_id"])] = {
                "pdf": str(result["pdf"]),
                "category_for_audit_only": str(result["category"]),
            }
        results_by_profile[profile] = {
            page_id: {
                "passed": sum(bool(item["passed"]) for item in items),
                "pass_ids": sorted(
                    str(item["id"]) for item in items if item["passed"]
                ),
            }
            for page_id, items in grouped.items()
        }
        profile_totals = {
            page_id: len(items) for page_id, items in grouped.items()
        }
        if not total_by_page:
            total_by_page = profile_totals
        elif profile_totals != total_by_page:
            raise ValueError(f"Page test universe differs for {profile}")

    rows: list[dict[str, Any]] = []
    for page_id in sorted(total_by_page):
        metadata = page_metadata[page_id]
        pdf_path = dataset_root / metadata["pdf"]
        rows.append(
            {
                "id": page_id,
                **metadata,
                "source_sha256": sha256(pdf_path),
                "features": extract_pdf_features(pdf_path),
                "total_tests": total_by_page[page_id],
                "passed_by_profile": {
                    profile: int(results_by_profile[profile][page_id]["passed"])
                    for profile in profiles
                },
            }
        )

    baseline = "infinity-parser2-flash"
    baseline_passed = sum(
        int(row["passed_by_profile"][baseline]) for row in rows
    )
    page_oracle_passed = sum(
        max(int(value) for value in row["passed_by_profile"].values())
        for row in rows
    )

    folds: list[dict[str, Any]] = []
    loo_passed = 0
    loo_seconds = 0.0
    for held_index, held in enumerate(rows):
        training = [row for index, row in enumerate(rows) if index != held_index]
        rule = best_stump(training, profiles, seconds_per_page)
        selected = choose_profile(rule, held)
        passed = int(held["passed_by_profile"][selected])
        loo_passed += passed
        loo_seconds += seconds_per_page[selected]
        folds.append(
            {
                "held_out_id": held["id"],
                "held_out_category_for_audit_only": held[
                    "category_for_audit_only"
                ],
                "selected_profile": selected,
                "passed": passed,
                "total": held["total_tests"],
                "rule": rule,
            }
        )

    fitted_rule = best_stump(rows, profiles, seconds_per_page)
    fitted_passed = sum(
        int(row["passed_by_profile"][choose_profile(fitted_rule, row)])
        for row in rows
    )
    total_tests = sum(int(row["total_tests"]) for row in rows)
    report = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "EXPLORATION_ONLY_NOT_DEPLOYABLE",
        "benchmark": comparison["benchmark"],
        "inputs": {
            "comparison": str(comparison_path),
            "comparison_sha256": sha256(comparison_path),
            "profile_report_sha256": report_hashes,
            "page_count": len(rows),
            "total_tests": total_tests,
            "holdout_used": False,
        },
        "method": {
            "model": "one numeric decision stump",
            "features": list(FEATURES),
            "category_excluded_from_features": True,
            "gold_usage": (
                "Development fact outcomes train each fold and the fitted "
                "diagnostic rule; held-out fold outcomes are not used to fit "
                "that fold."
            ),
            "warning": (
                "Fourteen pages are too few to validate a deployable router. "
                "Leave-one-out reduces direct leakage but does not prove "
                "publisher/template generalization."
            ),
        },
        "baselines": {
            baseline: {
                "passed": baseline_passed,
                "total": total_tests,
                "score": baseline_passed / total_tests,
                "estimated_seconds": len(rows) * seconds_per_page[baseline],
            },
            "page_level_gold_oracle": {
                "passed": page_oracle_passed,
                "total": total_tests,
                "score": page_oracle_passed / total_tests,
                "deployable": False,
            },
            "fact_level_gold_oracle": comparison["three_tool_oracle"],
        },
        "leave_one_page_out": {
            "passed": loo_passed,
            "total": total_tests,
            "score": loo_passed / total_tests,
            "estimated_seconds": loo_seconds,
            "folds": folds,
        },
        "all_development_pages_fitted_rule": {
            **fitted_rule,
            "passed": fitted_passed,
            "total": total_tests,
            "score": fitted_passed / total_tests,
            "deployable": False,
        },
        "pages": rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
