#!/usr/bin/env python3
"""Evaluate a pre-route, budget-capped MinerU specialist policy on development data.

Only source-image statistics and Docling output features are available to the
router. Every evaluated page receives an out-of-fold prediction. Gold is used
for development fitting/scoring, never as an inference feature.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from operations.tools.analyze_gold_free_quality_probes import markdown_features


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COMPARISON = ROOT / "benchmarks/reports/omnidocbench-dev-mineru-docling-cross-parser-complementarity-20260803.json"
DEFAULT_MANIFEST = ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json"
DEFAULT_MINERU_RUN = ROOT / "benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high/merged-experiment-short-root.json"
DEFAULT_DOCLING_RUN = ROOT / "benchmarks/runs/omnidocbench-dev70-docling-20260803/20260803T110008Z-source-docling-standard-accurate-249301a9/run.json"
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/budgeted-structure-prerouter-oof-v1-20260805.json"


FEATURE_NAMES = (
    "image_log_pixels",
    "image_aspect_log",
    "image_gray_mean",
    "image_gray_std",
    "image_ink_ratio",
    "image_edge_ratio",
    "image_entropy",
    "docling_log_chars",
    "docling_log_lines",
    "docling_log_nonempty_lines",
    "docling_log_table_lines",
    "docling_html_table_tags",
    "docling_formula_dollars",
    "docling_image_refs",
    "docling_alnum_ratio",
    "docling_compression_ratio",
    "docling_empty",
    "docling_replacement_chars",
)


def read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def image_features(path: Path) -> list[float]:
    with Image.open(path) as source:
        width, height = source.size
        image = source.convert("L")
        image.thumbnail((128, 128), Image.Resampling.BILINEAR)
        pixels = list(image.getdata())
        resized_width, resized_height = image.size
    count = max(1, len(pixels))
    mean = sum(pixels) / count
    variance = sum((value - mean) ** 2 for value in pixels) / count
    ink = sum(value < 235 for value in pixels) / count
    edges = 0
    comparisons = 0
    for y in range(resized_height):
        offset = y * resized_width
        for x in range(resized_width):
            value = pixels[offset + x]
            if x + 1 < resized_width:
                edges += abs(value - pixels[offset + x + 1]) >= 28
                comparisons += 1
            if y + 1 < resized_height:
                edges += abs(value - pixels[offset + resized_width + x]) >= 28
                comparisons += 1
    histogram = [0] * 32
    for value in pixels:
        histogram[min(31, value // 8)] += 1
    entropy = -sum(
        (bucket / count) * math.log2(bucket / count)
        for bucket in histogram
        if bucket
    )
    return [
        math.log1p(width * height),
        math.log((width + 1) / (height + 1)),
        mean / 255,
        math.sqrt(variance) / 255,
        ink,
        edges / comparisons if comparisons else 0.0,
        entropy / 5,
    ]


def features(page: dict[str, Any]) -> list[float]:
    image_path = ROOT / "benchmarks/external/omnidocbench-v1.7/images" / str(page["image"])
    docling_text = Path(str(page["docling_prediction"])).read_text(
        encoding="utf-8", errors="strict"
    )
    md = markdown_features(docling_text)
    return image_features(image_path) + [
        math.log1p(float(md["markdown_chars"])),
        math.log1p(float(md["markdown_lines"])),
        math.log1p(float(md["markdown_nonempty_lines"])),
        math.log1p(float(md["markdown_table_lines"])),
        float(md["markdown_html_table_tags"]),
        float(md["markdown_formula_dollars"]),
        float(md["markdown_image_refs"]),
        float(md["markdown_alnum_ratio"]),
        float(md["markdown_compression_ratio"]),
        float(not docling_text.strip()),
        float(md["markdown_replacement_chars"]),
    ]


def solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    n = len(vector)
    augmented = [matrix[i][:] + [vector[i]] for i in range(n)]
    for column in range(n):
        pivot = max(range(column, n), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            raise ValueError("singular ridge system")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        scale = augmented[column][column]
        augmented[column] = [value / scale for value in augmented[column]]
        for row in range(n):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor:
                augmented[row] = [
                    current - factor * pivot_value
                    for current, pivot_value in zip(
                        augmented[row], augmented[column], strict=True
                    )
                ]
    return [augmented[row][-1] for row in range(n)]


def fit_ridge(vectors: list[list[float]], targets: list[float], alpha: float) -> dict[str, Any]:
    width = len(vectors[0])
    means = [statistics.fmean(row[column] for row in vectors) for column in range(width)]
    scales = []
    for column in range(width):
        variance = statistics.fmean(
            (row[column] - means[column]) ** 2 for row in vectors
        )
        scales.append(math.sqrt(variance) or 1.0)
    design = [
        [1.0]
        + [(row[column] - means[column]) / scales[column] for column in range(width)]
        for row in vectors
    ]
    size = width + 1
    gram = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for row, target in zip(design, targets, strict=True):
        for i in range(size):
            rhs[i] += row[i] * target
            for j in range(size):
                gram[i][j] += row[i] * row[j]
    for i in range(1, size):
        gram[i][i] += alpha
    return {"means": means, "scales": scales, "weights": solve(gram, rhs)}


def predict(model: dict[str, Any], vector: list[float]) -> float:
    standardized = [
        (value - mean) / scale
        for value, mean, scale in zip(
            vector, model["means"], model["scales"], strict=True
        )
    ]
    return model["weights"][0] + sum(
        weight * value
        for weight, value in zip(model["weights"][1:], standardized, strict=True)
    )


def pearson(left: list[float], right: list[float]) -> float | None:
    left_mean = statistics.fmean(left)
    right_mean = statistics.fmean(right)
    numerator = sum((a - left_mean) * (b - right_mean) for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum((value - left_mean) ** 2 for value in left))
    right_norm = math.sqrt(sum((value - right_mean) ** 2 for value in right))
    return numerator / (left_norm * right_norm) if left_norm and right_norm else None


def route_quality(
    manifest: dict[str, Any], pages: dict[str, dict[str, Any]], selected: set[str]
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    all_values = []
    for axis, quality_field in (("table", "table"), ("reading_order", "reading_order")):
        baseline = []
        routed = []
        mineru_all = []
        for item in manifest["items"]:
            if item["axis"] != axis:
                continue
            page = pages[str(item["page_id"])]
            docling = float(page["docling_quality"][quality_field])
            mineru = float(page["mineru_quality"][quality_field])
            baseline.append(docling)
            mineru_all.append(mineru)
            routed.append(mineru if str(item["page_id"]) in selected else docling)
            all_values.append((docling, routed[-1], mineru))
        result[axis] = {
            "items": len(routed),
            "docling_baseline_mean": statistics.fmean(baseline),
            "budgeted_route_mean": statistics.fmean(routed),
            "all_mineru_mean_over_budget_reference": statistics.fmean(mineru_all),
            "route_minus_docling": statistics.fmean(routed) - statistics.fmean(baseline),
        }
    result["aggregate_40_axis_items"] = {
        "docling_baseline_mean": statistics.fmean(value[0] for value in all_values),
        "budgeted_route_mean": statistics.fmean(value[1] for value in all_values),
        "all_mineru_mean_over_budget_reference": statistics.fmean(value[2] for value in all_values),
    }
    result["aggregate_40_axis_items"]["route_minus_docling"] = (
        result["aggregate_40_axis_items"]["budgeted_route_mean"]
        - result["aggregate_40_axis_items"]["docling_baseline_mean"]
    )
    return result


def build(
    comparison_path: Path,
    manifest_path: Path,
    mineru_run_path: Path,
    docling_run_path: Path,
    alpha: float = 10.0,
    folds: int = 5,
    budget_seconds_per_100_pages: float = 1800.0,
) -> dict[str, Any]:
    comparison_path = comparison_path.resolve()
    manifest_path = manifest_path.resolve()
    mineru_run_path = mineru_run_path.resolve()
    docling_run_path = docling_run_path.resolve()
    comparison = read(comparison_path)
    manifest = read(manifest_path)
    mineru_run = read(mineru_run_path)
    docling_run = read(docling_run_path)
    pages_list = sorted(comparison["pages"], key=lambda page: str(page["id"]))
    vectors = [features(page) for page in pages_list]
    targets = [
        float(page["comparison"]["mineru_quality_mean"])
        - float(page["comparison"]["docling_quality_mean"])
        for page in pages_list
    ]
    predictions = [0.0] * len(pages_list)
    fold_rows = []
    for fold in range(folds):
        train = [index for index in range(len(pages_list)) if index % folds != fold]
        test = [index for index in range(len(pages_list)) if index % folds == fold]
        model = fit_ridge([vectors[index] for index in train], [targets[index] for index in train], alpha)
        for index in test:
            predictions[index] = predict(model, vectors[index])
        fold_rows.append({"fold": fold, "train_pages": len(train), "test_pages": len(test)})
    page_rows = []
    for page, target, prediction, vector in zip(
        pages_list, targets, predictions, vectors, strict=True
    ):
        page_rows.append(
            {
                "page_id": str(page["id"]),
                "fold": pages_list.index(page) % folds,
                "actual_mineru_minus_docling_mean_quality": target,
                "oof_predicted_mineru_gain": prediction,
                "features": dict(zip(FEATURE_NAMES, vector, strict=True)),
            }
        )
    prediction_by_id = {row["page_id"]: row for row in page_rows}
    pages = {str(page["id"]): page for page in pages_list}
    selected_page_ids = sorted({str(item["page_id"]) for item in manifest["items"]})
    selected_count = len(selected_page_ids)
    docling_per_page = float(docling_run["elapsed_seconds"]) / 70
    mineru_per_page = float(mineru_run["elapsed_seconds"]) / 70
    scaled_budget = budget_seconds_per_100_pages * selected_count / 100
    docling_baseline_seconds = docling_per_page * selected_count
    specialist_slots = max(
        0, math.floor((scaled_budget - docling_baseline_seconds - 1e-9) / mineru_per_page)
    )
    ranked = sorted(
        selected_page_ids,
        key=lambda page_id: (
            prediction_by_id[page_id]["oof_predicted_mineru_gain"],
            page_id,
        ),
        reverse=True,
    )
    selected = set(ranked[:specialist_slots])
    projected_seconds = docling_baseline_seconds + len(selected) * mineru_per_page
    quality = route_quality(manifest, pages, selected)

    actual_page_gain: dict[str, float] = {}
    for page_id in selected_page_ids:
        gains = []
        for item in manifest["items"]:
            if str(item["page_id"]) != page_id:
                continue
            field = "table" if item["axis"] == "table" else "reading_order"
            gains.append(
                float(pages[page_id]["mineru_quality"][field])
                - float(pages[page_id]["docling_quality"][field])
            )
        actual_page_gain[page_id] = statistics.fmean(gains)
    oracle_selected = set(
        sorted(selected_page_ids, key=lambda page_id: (actual_page_gain[page_id], page_id), reverse=True)[
            :specialist_slots
        ]
    )
    oracle_quality = route_quality(manifest, pages, oracle_selected)
    positive_selected = sum(actual_page_gain[page_id] > 0 for page_id in selected)
    random_generator = random.Random(20260805)
    random_gains = []
    for _ in range(10_000):
        random_selected = set(random_generator.sample(selected_page_ids, specialist_slots))
        random_quality = route_quality(manifest, pages, random_selected)
        random_gains.append(
            random_quality["aggregate_40_axis_items"]["route_minus_docling"]
        )
    random_gains.sort()
    policy_gain = quality["aggregate_40_axis_items"]["route_minus_docling"]

    def quantile(values: list[float], probability: float) -> float:
        return values[round((len(values) - 1) * probability)]

    return {
        "schema_version": "falconest-budgeted-structure-prerouter-1.0",
        "status": "DEVELOPMENT_OOF_PREROUTER_DIAGNOSTIC_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "holdout": False,
        "promoted": False,
        "gold_used_at_inference": False,
        "gold_used_for_development_weight_fitting": True,
        "all_pages_retained_in_scoring": True,
        "selection_uses_only_input_and_docling_output": True,
        "feature_names": list(FEATURE_NAMES),
        "model": {
            "method": "fixed-5-fold out-of-fold ridge regression",
            "alpha_precommitted": alpha,
            "fold_assignment": "page-id sorted index modulo 5",
            "folds": fold_rows,
            "oof_pearson_predicted_vs_actual_gain": pearson(predictions, targets),
            "oof_mean_squared_error": statistics.fmean(
                (prediction - target) ** 2
                for prediction, target in zip(predictions, targets, strict=True)
            ),
        },
        "budget": {
            "strict_seconds_per_100_pages": budget_seconds_per_100_pages,
            "selected_unique_pages": selected_count,
            "scaled_budget_seconds": scaled_budget,
            "docling_baseline_seconds": docling_baseline_seconds,
            "mineru_specialist_seconds_per_page_from_70_page_run": mineru_per_page,
            "specialist_page_slots": specialist_slots,
            "selected_specialist_pages": len(selected),
            "projected_total_seconds": projected_seconds,
            "projected_seconds_per_100_pages": projected_seconds / selected_count * 100,
            "within_budget_projection": projected_seconds < scaled_budget,
            "actual_selected_page_runtime_measured": False,
        },
        "policy": {
            "rank": "descending out-of-fold predicted MinerU mean-quality gain",
            "selected_page_ids": sorted(selected),
            "selected_pages_with_positive_actual_gain_posthoc": positive_selected,
            "selected_pages_with_nonpositive_actual_gain_posthoc": len(selected) - positive_selected,
        },
        "quality": quality,
        "budget_matched_oracle_upper_bound": {
            "uses_gold_for_selection": True,
            "deployable": False,
            "selected_page_ids": sorted(oracle_selected),
            "quality": oracle_quality,
        },
        "budget_matched_random_reference": {
            "seed": 20260805,
            "draws": len(random_gains),
            "mean_route_minus_docling": statistics.fmean(random_gains),
            "p05_route_minus_docling": quantile(random_gains, 0.05),
            "median_route_minus_docling": quantile(random_gains, 0.5),
            "p95_route_minus_docling": quantile(random_gains, 0.95),
            "fraction_draws_at_or_below_oof_policy": sum(
                gain <= policy_gain for gain in random_gains
            )
            / len(random_gains),
            "policy_minus_random_mean": policy_gain - statistics.fmean(random_gains),
        },
        "page_predictions": page_rows,
        "sources": {
            "comparison": {"path": str(comparison_path), "sha256": sha(comparison_path)},
            "manifest": {"path": str(manifest_path), "sha256": sha(manifest_path)},
            "mineru_run": {"path": str(mineru_run_path), "sha256": sha(mineru_run_path)},
            "docling_run": {"path": str(docling_run_path), "sha256": sha(docling_run_path)},
        },
        "claim_boundary": (
            "This is an out-of-fold development diagnostic, not holdout evidence. The router "
            "uses only source-image and Docling-output features, but its weights use development "
            "Gold. Specialist cost is projected from a whole 70-page MinerU run; selected-page "
            "runtime is not measured. The Gold-selected oracle is an upper bound and the fixed "
            "random reference does not validate generalization. No route "
            "is promoted without an actual budgeted run and a new frozen holdout."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--mineru-run", type=Path, default=DEFAULT_MINERU_RUN)
    parser.add_argument("--docling-run", type=Path, default=DEFAULT_DOCLING_RUN)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    report = build(args.comparison, args.manifest, args.mineru_run, args.docling_run)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    aggregate = report["quality"]["aggregate_40_axis_items"]
    print(
        json.dumps(
            {
                "status": report["status"],
                "slots": report["budget"]["specialist_page_slots"],
                "projected_seconds_per_100_pages": report["budget"][
                    "projected_seconds_per_100_pages"
                ],
                "route_minus_docling": aggregate["route_minus_docling"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
