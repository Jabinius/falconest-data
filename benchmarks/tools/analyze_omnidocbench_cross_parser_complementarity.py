from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from typing import Any

from operations.tools.analyze_gold_free_quality_probes import (
    binary_metrics,
    cross_validated_logistic,
    markdown_features,
    predict_logistic,
    roc_auc,
)
from benchmarks.tools.analyze_omnidocbench_official_failures import group_sample_scores


ROOT = Path(__file__).resolve().parents[2]
TOKEN = re.compile(r"[\w\u3400-\u9fff]+", flags=re.UNICODE)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metric_inventory(root: Path) -> dict[str, dict[str, float]]:
    text = read_json(root / "predictions_quick_match_text_block_per_page_edit.json")
    order = read_json(root / "predictions_quick_match_reading_order_per_page_edit.json")
    table_samples = read_json(root / "predictions_quick_match_table_per_table_TEDS.json")
    formula_samples = read_json(root / "predictions_quick_match_display_formula_per_sample_CDM.json")
    return {
        "text": {str(key): float(value) for key, value in text.items()},
        "reading_order": {str(key): float(value) for key, value in order.items()},
        "table": group_sample_scores(table_samples, "TEDS"),
        "formula": group_sample_scores(formula_samples),
    }


def quality_values(metrics: dict[str, dict[str, float]], image_name: str) -> dict[str, float | None]:
    return {
        "text": 1.0 - metrics["text"][image_name] if image_name in metrics["text"] else None,
        "reading_order": (
            1.0 - metrics["reading_order"][image_name]
            if image_name in metrics["reading_order"]
            else None
        ),
        "table": metrics["table"].get(image_name),
        "formula": metrics["formula"].get(image_name),
    }


def compare_quality(
    mineru: dict[str, float | None], docling: dict[str, float | None]
) -> dict[str, Any]:
    axes = [name for name in mineru if mineru[name] is not None and docling[name] is not None]
    deltas = {name: float(docling[name]) - float(mineru[name]) for name in axes}
    mineru_mean = fmean(float(mineru[name]) for name in axes) if axes else None
    docling_mean = fmean(float(docling[name]) for name in axes) if axes else None
    delta = docling_mean - mineru_mean if axes else None
    return {
        "axes": axes,
        "mineru_quality_mean": mineru_mean,
        "docling_quality_mean": docling_mean,
        "docling_minus_mineru": delta,
        "axis_deltas": deltas,
        "docling_meaningfully_better": bool(delta is not None and delta > 0.02),
    }


def token_jaccard(left: str, right: str) -> float:
    left_tokens = set(TOKEN.findall(left.lower())[:5000])
    right_tokens = set(TOKEN.findall(right.lower())[:5000])
    union = left_tokens | right_tokens
    return len(left_tokens & right_tokens) / len(union) if union else 1.0


FEATURE_NAMES = (
    "mineru_log_chars",
    "docling_log_chars",
    "signed_log_char_ratio",
    "absolute_log_char_ratio",
    "token_jaccard",
    "signed_table_line_delta",
    "absolute_table_line_delta",
    "signed_formula_delta",
    "signed_image_ref_delta",
    "alnum_ratio_delta",
    "compression_ratio_delta",
    "docling_empty",
)


def disagreement_features(mineru_text: str, docling_text: str) -> tuple[dict[str, float], list[float]]:
    mineru = markdown_features(mineru_text)
    docling = markdown_features(docling_text)
    log_ratio = math.log((float(docling["markdown_chars"]) + 1) / (float(mineru["markdown_chars"]) + 1))
    values = [
        math.log1p(float(mineru["markdown_chars"])),
        math.log1p(float(docling["markdown_chars"])),
        log_ratio,
        abs(log_ratio),
        token_jaccard(mineru_text, docling_text),
        float(docling["markdown_table_lines"]) - float(mineru["markdown_table_lines"]),
        abs(float(docling["markdown_table_lines"]) - float(mineru["markdown_table_lines"])),
        float(docling["markdown_formula_dollars"]) - float(mineru["markdown_formula_dollars"]),
        float(docling["markdown_image_refs"]) - float(mineru["markdown_image_refs"]),
        float(docling["markdown_alnum_ratio"]) - float(mineru["markdown_alnum_ratio"]),
        float(docling["markdown_compression_ratio"]) - float(mineru["markdown_compression_ratio"]),
        float(not docling_text.strip()),
    ]
    return dict(zip(FEATURE_NAMES, values, strict=True)), values


def notebook_scorecard(report: dict[str, Any]) -> dict[str, float | None]:
    summary = report.get("official_summary", {}).get("notebook_metric_summary", {})
    metrics = summary.get("metrics", {})
    return {
        "overall_notebook": summary.get("overall_notebook"),
        "text_edit_distance": metrics.get("text_block_Edit_dist", {}).get("raw"),
        "formula_cdm_percent": metrics.get("display_formula_CDM", {}).get("notebook_value"),
        "table_teds_percent": metrics.get("table_TEDS", {}).get("notebook_value"),
        "table_structure_teds_percent": metrics.get("table_TEDS_structure_only", {}).get("notebook_value"),
        "reading_order_edit_distance": metrics.get("reading_order_Edit_dist", {}).get("raw"),
    }


def analyze(
    mineru_metrics_root: Path,
    docling_metrics_root: Path,
    ground_truth_path: Path,
    mineru_failure_analysis_path: Path,
    docling_preparation_path: Path,
    mineru_official_path: Path,
    docling_official_path: Path,
) -> dict[str, Any]:
    ground_truth = read_json(ground_truth_path)
    mineru_metrics = metric_inventory(mineru_metrics_root)
    docling_metrics = metric_inventory(docling_metrics_root)
    mineru_analysis = read_json(mineru_failure_analysis_path)
    docling_preparation = read_json(docling_preparation_path)
    mineru_predictions = {
        page["id"]: Path(page["prediction"]) for page in mineru_analysis["pages"]
    }
    docling_predictions = {
        record["source_stem"]: Path(record["prediction"])
        for record in docling_preparation["records"]
    }
    pages = []
    vectors: list[list[float]] = []
    labels: list[bool] = []
    ids: list[str] = []
    for item in ground_truth:
        page_info = item["page_info"]
        image_name = str(page_info["image_path"])
        page_id = Path(image_name).stem
        mineru_quality = quality_values(mineru_metrics, image_name)
        docling_quality = quality_values(docling_metrics, image_name)
        comparison = compare_quality(mineru_quality, docling_quality)
        mineru_text = mineru_predictions[page_id].read_text(encoding="utf-8")
        docling_text = docling_predictions[page_id].read_text(encoding="utf-8")
        features, vector = disagreement_features(mineru_text, docling_text)
        pages.append(
            {
                "id": page_id,
                "image": image_name,
                "attributes": page_info.get("page_attribute", {}),
                "mineru_quality": mineru_quality,
                "docling_quality": docling_quality,
                "comparison": comparison,
                "gold_free_disagreement_features": features,
                "mineru_prediction": str(mineru_predictions[page_id]),
                "docling_prediction": str(docling_predictions[page_id]),
            }
        )
        ids.append(page_id)
        vectors.append(vector)
        labels.append(comparison["docling_meaningfully_better"])

    learned = cross_validated_logistic(ids, vectors, labels)
    probabilities = learned.pop("probabilities")
    folds = learned.pop("fold_assignment")
    for page, probability, fold in zip(pages, probabilities, folds, strict=True):
        page["development_router_candidate"] = {
            "out_of_fold_docling_better_probability": probability,
            "fold": fold,
        }
    axis_summary = {}
    for axis in ("text", "reading_order", "table", "formula"):
        deltas = [
            page["comparison"]["axis_deltas"][axis]
            for page in pages
            if axis in page["comparison"]["axis_deltas"]
        ]
        axis_summary[axis] = {
            "pages": len(deltas),
            "docling_wins": sum(delta > 1e-12 for delta in deltas),
            "ties": sum(abs(delta) <= 1e-12 for delta in deltas),
            "mineru_wins": sum(delta < -1e-12 for delta in deltas),
            "mean_docling_minus_mineru_quality": fmean(deltas) if deltas else None,
            "development_oracle_mean_gain_over_mineru": (
                fmean(max(0.0, delta) for delta in deltas) if deltas else None
            ),
        }
    thresholds = {
        str(threshold): binary_metrics(labels, [value >= threshold for value in probabilities])
        for threshold in (0.3, 0.5, 0.7)
    }
    full_model = learned["full_development_model"]
    full_model["feature_names"] = list(FEATURE_NAMES)
    full_model["weights"] = dict(zip(FEATURE_NAMES, full_model["weights"].values(), strict=True))
    full_model["means"] = dict(zip(FEATURE_NAMES, full_model["means"].values(), strict=True))
    full_model["scales"] = dict(zip(FEATURE_NAMES, full_model["scales"].values(), strict=True))
    learned["full_development_model"] = full_model
    route_counts = Counter(
        "docling_candidate" if probability >= 0.7 else "mineru_candidate"
        for probability in probabilities
    )
    mineru_official = read_json(mineru_official_path)
    docling_official = read_json(docling_official_path)
    return {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_CROSS_PARSER_ROUTER_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "page_count": len(pages),
        "frozen_holdout_used": False,
        "methods": {
            "mineru": {"scorecard": notebook_scorecard(mineru_official)},
            "docling": {
                "scorecard": notebook_scorecard(docling_official),
                "conversion_seconds": 574.155999999999,
                "seconds_per_100_pages": 574.155999999999 / 70 * 100,
                "empty_predictions": docling_preparation["empty_predictions"],
            },
        },
        "axis_complementarity": axis_summary,
        "page_mean_comparison": {
            "docling_meaningfully_better_pages": sum(labels),
            "mineru_or_tie_pages": len(labels) - sum(labels),
            "definition": "mean available axis quality improves by more than 0.02",
        },
        "gold_free_router_candidate": {
            "features": list(FEATURE_NAMES),
            "gold_used_at_inference": False,
            "gold_used_for_development_weight_fitting": True,
            "method": "5-fold stratified out-of-fold regularized logistic regression",
            "out_of_fold_auc": roc_auc(labels, probabilities),
            "thresholds": thresholds,
            "route_counts_at_0_7": dict(sorted(route_counts.items())),
            **learned,
            "promotion_status": "NOT_PROMOTED_FROZEN_HOLDOUT_REQUIRED",
        },
        "best_docling_pages": sorted(
            (
                {
                    "id": page["id"],
                    "attributes": page["attributes"],
                    "quality_gain": page["comparison"]["docling_minus_mineru"],
                    "axis_deltas": page["comparison"]["axis_deltas"],
                }
                for page in pages
                if page["comparison"]["docling_minus_mineru"] is not None
            ),
            key=lambda value: value["quality_gain"],
            reverse=True,
        )[:15],
        "pages": pages,
        "inputs": {
            "mineru_metrics_root": str(mineru_metrics_root),
            "docling_metrics_root": str(docling_metrics_root),
            "ground_truth": str(ground_truth_path),
            "mineru_official": str(mineru_official_path),
            "mineru_official_sha256": sha256(mineru_official_path),
            "docling_official": str(docling_official_path),
            "docling_official_sha256": sha256(docling_official_path),
        },
        "claim_boundary": (
            "All page labels, oracle gains, model weights, and thresholds were derived from "
            "development Gold. The disagreement features themselves require no Gold at "
            "inference, but this router is not deployable until frozen on an unseen holdout. "
            "The oracle is an upper bound, not an attainable automatic-routing result."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mineru_metrics_root", type=Path)
    parser.add_argument("docling_metrics_root", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("mineru_failure_analysis", type=Path)
    parser.add_argument("docling_preparation", type=Path)
    parser.add_argument("mineru_official", type=Path)
    parser.add_argument("docling_official", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = analyze(
        args.mineru_metrics_root.resolve(), args.docling_metrics_root.resolve(),
        args.ground_truth.resolve(), args.mineru_failure_analysis.resolve(),
        args.docling_preparation.resolve(), args.mineru_official.resolve(),
        args.docling_official.resolve(),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output.resolve()),
        "pages": result["page_count"],
        "docling_better_pages": result["page_mean_comparison"]["docling_meaningfully_better_pages"],
        "router_oof_auc": result["gold_free_router_candidate"]["out_of_fold_auc"],
        "axis_complementarity": result["axis_complementarity"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
