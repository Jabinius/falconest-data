from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import zlib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = (
    ROOT
    / "benchmarks"
    / "reports"
    / "omnidocbench-dev-mineru-3.4.4-official-failure-analysis-20260803.json"
)
DEFAULT_OUTPUT = (
    ROOT
    / "benchmarks"
    / "reports"
    / "omnidocbench-dev-mineru-gold-free-quality-probes-v2-20260803.json"
)


def _ratio(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def markdown_features(text: str) -> dict[str, float | int]:
    lines = text.splitlines()
    nonempty = [line for line in lines if line.strip()]
    table_lines = [line for line in nonempty if line.strip().startswith("|")]
    pipe_counts = [line.count("|") for line in table_lines]
    dominant_pipe_count = Counter(pipe_counts).most_common(1)[0][1] if pipe_counts else 0
    encoded = text.encode("utf-8")
    alnum = sum(character.isalnum() for character in text)
    cjk = sum("\u3400" <= character <= "\u9fff" for character in text)
    latex_dollars = len(re.findall(r"(?<!\\)\$", text))
    return {
        "markdown_chars": len(text),
        "markdown_utf8_bytes": len(encoded),
        "markdown_lines": len(lines),
        "markdown_nonempty_lines": len(nonempty),
        "markdown_alnum_chars": alnum,
        "markdown_cjk_chars": cjk,
        "markdown_replacement_chars": text.count("\ufffd"),
        "markdown_null_chars": text.count("\x00"),
        "markdown_image_refs": len(re.findall(r"!\[[^\]]*\]\([^)]*\)", text)),
        "markdown_table_lines": len(table_lines),
        "markdown_table_pipe_modes_missed": len(table_lines) - dominant_pipe_count,
        "markdown_html_table_tags": len(re.findall(r"<table\b", text, flags=re.I)),
        "markdown_formula_dollars": latex_dollars,
        "markdown_formula_dollar_unbalanced": int(latex_dollars % 2 != 0),
        "markdown_formula_environments": len(re.findall(r"\\begin\{", text)),
        "markdown_max_line_chars": max((len(line) for line in lines), default=0),
        "markdown_alnum_ratio": _ratio(alnum, len(text)),
        "markdown_cjk_ratio": _ratio(cjk, alnum),
        "markdown_compression_ratio": _ratio(len(zlib.compress(encoded)), len(encoded)),
    }


def pdf_features(path: Path) -> dict[str, float | int]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - runtime guidance
        raise RuntimeError("pypdf is required; use the bundled PDF Python runtime") from exc

    reader = PdfReader(path)
    if len(reader.pages) != 1:
        raise ValueError(f"quality probe expects one-page PDF, got {len(reader.pages)}: {path}")
    page = reader.pages[0]
    extracted = page.extract_text() or ""
    content = page.get_contents()
    content_bytes = content.get_data() if content is not None else b""
    def resolve(value: Any, fallback: Any) -> Any:
        if value is None:
            return fallback
        try:
            return value.get_object()
        except AttributeError:
            return value

    resources = resolve(page.get("/Resources"), {})
    fonts = resolve(resources.get("/Font") if isinstance(resources, dict) else None, {})
    xobjects = resolve(
        resources.get("/XObject") if isinstance(resources, dict) else None, {}
    )
    image_objects = 0
    form_objects = 0
    for reference in xobjects.values() if hasattr(xobjects, "values") else []:
        try:
            subtype = reference.get_object().get("/Subtype")
        except Exception:
            continue
        image_objects += int(subtype == "/Image")
        form_objects += int(subtype == "/Form")
    mediabox = page.mediabox
    annotations = resolve(page.get("/Annots"), [])
    return {
        "pdf_pages": len(reader.pages),
        "pdf_object_text_chars": len(extracted),
        "pdf_object_text_alnum_chars": sum(character.isalnum() for character in extracted),
        "pdf_content_stream_bytes": len(content_bytes),
        "pdf_image_xobjects": image_objects,
        "pdf_form_xobjects": form_objects,
        "pdf_font_resources": len(fonts),
        "pdf_annotations": len(annotations),
        "pdf_width_points": float(mediabox.width),
        "pdf_height_points": float(mediabox.height),
        "pdf_text_show_operators": len(re.findall(rb"\b(?:Tj|TJ)\b", content_bytes)),
        "pdf_draw_xobject_operators": len(re.findall(rb"\bDo\b", content_bytes)),
    }


def derive_probe(features: dict[str, float | int]) -> dict[str, Any]:
    markdown_chars = int(features["markdown_chars"])
    markdown_alnum = int(features["markdown_alnum_chars"])
    object_alnum = int(features["pdf_object_text_alnum_chars"])
    image_objects = int(features["pdf_image_xobjects"])
    ratio = _ratio(markdown_alnum, object_alnum)
    flags = {
        "empty_or_tiny_output": markdown_alnum < 40,
        "object_text_omission": object_alnum >= 150 and ratio < 0.35,
        "object_text_expansion": object_alnum >= 100 and ratio > 5.0,
        "scan_or_vector_text_without_object_text": object_alnum < 20
        and (image_objects > 0 or int(features["pdf_draw_xobject_operators"]) > 0)
        and markdown_alnum >= 40,
        "table_column_inconsistency": int(features["markdown_table_lines"]) >= 3
        and _ratio(
            int(features["markdown_table_pipe_modes_missed"]),
            int(features["markdown_table_lines"]),
        )
        > 0.20,
        "table_heavy_output": int(features["markdown_table_lines"]) >= 20,
        "formula_delimiter_imbalance": bool(features["markdown_formula_dollar_unbalanced"]),
        "invalid_unicode": int(features["markdown_replacement_chars"]) > 0
        or int(features["markdown_null_chars"]) > 0,
        "extreme_single_line": int(features["markdown_max_line_chars"]) > 4000,
        "very_low_text_density": markdown_chars >= 100
        and float(features["markdown_alnum_ratio"]) < 0.18,
    }
    weights = {
        "empty_or_tiny_output": 4,
        "object_text_omission": 0,
        "object_text_expansion": 0,
        "scan_or_vector_text_without_object_text": 0,
        "table_column_inconsistency": 1,
        "table_heavy_output": 2,
        "formula_delimiter_imbalance": 2,
        "invalid_unicode": 5,
        "extreme_single_line": 1,
        "very_low_text_density": 1,
    }
    score = sum(weights[name] for name, active in flags.items() if active)
    if flags["invalid_unicode"]:
        route = "mandatory_review"
    elif flags["table_column_inconsistency"] or flags["table_heavy_output"]:
        route = "table_specialist"
    elif flags["formula_delimiter_imbalance"]:
        route = "formula_specialist"
    elif score:
        route = "secondary_parser"
    else:
        route = "mineru_accept"
    return {
        "object_to_markdown_alnum_ratio": ratio,
        "flags": flags,
        "risk_score": score,
        "recommended_route": route,
        "gold_used": False,
    }


def page_loss(metrics: dict[str, Any]) -> dict[str, float | None]:
    text = metrics.get("text_edit_distance")
    order = metrics.get("reading_order_edit_distance")
    table = metrics.get("table_teds")
    formula = metrics.get("formula_cdm")
    losses = {
        "text": float(text) if text is not None else None,
        "reading_order": float(order) if order is not None else None,
        "table": 1.0 - float(table) if table is not None else None,
        "formula": 1.0 - float(formula) if formula is not None else None,
    }
    available = [value for value in losses.values() if value is not None]
    losses["max"] = max(available) if available else 0.0
    return losses


def binary_metrics(labels: list[bool], predictions: list[bool]) -> dict[str, float | int]:
    tp = sum(label and prediction for label, prediction in zip(labels, predictions, strict=True))
    fp = sum(not label and prediction for label, prediction in zip(labels, predictions, strict=True))
    fn = sum(label and not prediction for label, prediction in zip(labels, predictions, strict=True))
    tn = len(labels) - tp - fp - fn
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "specificity": _ratio(tn, tn + fp),
    }


def roc_auc(labels: list[bool], scores: list[float]) -> float | None:
    positive = [score for label, score in zip(labels, scores, strict=True) if label]
    negative = [score for label, score in zip(labels, scores, strict=True) if not label]
    if not positive or not negative:
        return None
    wins = 0.0
    for p_score in positive:
        for n_score in negative:
            wins += float(p_score > n_score) + 0.5 * float(p_score == n_score)
    return wins / (len(positive) * len(negative))


def _ranks(values: Iterable[float]) -> list[float]:
    values = list(values)
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(order):
        end = cursor + 1
        while end < len(order) and values[order[end]] == values[order[cursor]]:
            end += 1
        rank = (cursor + end - 1) / 2 + 1
        for index in order[cursor:end]:
            ranks[index] = rank
        cursor = end
    return ranks


def spearman(values: list[float], targets: list[float]) -> float | None:
    if len(values) < 3 or len(set(values)) < 2 or len(set(targets)) < 2:
        return None
    x = _ranks(values)
    y = _ranks(targets)
    x_mean = statistics.fmean(x)
    y_mean = statistics.fmean(y)
    numerator = sum((a - x_mean) * (b - y_mean) for a, b in zip(x, y, strict=True))
    denominator = math.sqrt(
        sum((a - x_mean) ** 2 for a in x) * sum((b - y_mean) ** 2 for b in y)
    )
    return numerator / denominator if denominator else None


LEARNED_FEATURES = (
    "log_markdown_chars",
    "log_table_lines",
    "table_line_fraction",
    "table_pipe_miss_fraction",
    "markdown_alnum_ratio",
    "markdown_cjk_ratio",
    "markdown_compression_ratio",
    "log_markdown_image_refs",
    "log_formula_dollars",
    "log_max_line_chars",
    "formula_unbalanced",
    "invalid_unicode",
)


def learned_feature_vector(features: dict[str, float | int]) -> list[float]:
    lines = float(features["markdown_nonempty_lines"])
    table_lines = float(features["markdown_table_lines"])
    return [
        math.log1p(float(features["markdown_chars"])),
        math.log1p(table_lines),
        _ratio(table_lines, lines),
        _ratio(float(features["markdown_table_pipe_modes_missed"]), table_lines),
        float(features["markdown_alnum_ratio"]),
        float(features["markdown_cjk_ratio"]),
        float(features["markdown_compression_ratio"]),
        math.log1p(float(features["markdown_image_refs"])),
        math.log1p(float(features["markdown_formula_dollars"])),
        math.log1p(float(features["markdown_max_line_chars"])),
        float(features["markdown_formula_dollar_unbalanced"]),
        float(
            int(features["markdown_replacement_chars"]) > 0
            or int(features["markdown_null_chars"]) > 0
        ),
    ]


def _sigmoid(value: float) -> float:
    value = max(-35.0, min(35.0, value))
    return 1.0 / (1.0 + math.exp(-value))


def fit_logistic(
    vectors: list[list[float]], labels: list[bool], *, epochs: int = 900
) -> dict[str, Any]:
    if not vectors or len(vectors) != len(labels):
        raise ValueError("vectors and labels must be non-empty and aligned")
    dimensions = len(vectors[0])
    means = [statistics.fmean(row[index] for row in vectors) for index in range(dimensions)]
    scales = []
    for index, mean in enumerate(means):
        variance = statistics.fmean((row[index] - mean) ** 2 for row in vectors)
        scales.append(math.sqrt(variance) or 1.0)
    standardized = [
        [(row[index] - means[index]) / scales[index] for index in range(dimensions)]
        for row in vectors
    ]
    weights = [0.0] * dimensions
    positives = sum(labels)
    negatives = len(labels) - positives
    intercept = math.log((positives + 0.5) / (negatives + 0.5))
    positive_weight = len(labels) / (2 * positives) if positives else 1.0
    negative_weight = len(labels) / (2 * negatives) if negatives else 1.0
    for epoch in range(epochs):
        gradient = [0.0] * dimensions
        intercept_gradient = 0.0
        for row, label in zip(standardized, labels, strict=True):
            probability = _sigmoid(intercept + sum(a * b for a, b in zip(weights, row, strict=True)))
            sample_weight = positive_weight if label else negative_weight
            error = (probability - float(label)) * sample_weight
            intercept_gradient += error
            for index, value in enumerate(row):
                gradient[index] += error * value
        learning_rate = 0.16 / math.sqrt(1.0 + epoch / 80)
        intercept -= learning_rate * intercept_gradient / len(labels)
        for index in range(dimensions):
            regularized = gradient[index] / len(labels) + 0.04 * weights[index]
            weights[index] -= learning_rate * regularized
    return {
        "means": means,
        "scales": scales,
        "weights": weights,
        "intercept": intercept,
    }


def predict_logistic(model: dict[str, Any], vector: list[float]) -> float:
    standardized = [
        (value - model["means"][index]) / model["scales"][index]
        for index, value in enumerate(vector)
    ]
    return _sigmoid(
        model["intercept"]
        + sum(
            weight * value
            for weight, value in zip(model["weights"], standardized, strict=True)
        )
    )


def stratified_folds(ids: list[str], labels: list[bool], fold_count: int = 5) -> list[int]:
    folds = [0] * len(ids)
    for label in (False, True):
        indices = [index for index, value in enumerate(labels) if value == label]
        indices.sort(key=lambda index: hashlib.sha256(ids[index].encode("utf-8")).hexdigest())
        for position, index in enumerate(indices):
            folds[index] = position % fold_count
    return folds


def cross_validated_logistic(
    ids: list[str], vectors: list[list[float]], labels: list[bool], fold_count: int = 5
) -> dict[str, Any]:
    folds = stratified_folds(ids, labels, fold_count)
    probabilities = [0.0] * len(ids)
    fold_summaries = []
    for fold in range(fold_count):
        train = [index for index, value in enumerate(folds) if value != fold]
        test = [index for index, value in enumerate(folds) if value == fold]
        model = fit_logistic([vectors[index] for index in train], [labels[index] for index in train])
        for index in test:
            probabilities[index] = predict_logistic(model, vectors[index])
        fold_summaries.append(
            {
                "fold": fold,
                "train_pages": len(train),
                "test_pages": len(test),
                "test_severe_pages": sum(labels[index] for index in test),
            }
        )
    full_model = fit_logistic(vectors, labels)
    feature_names = (
        LEARNED_FEATURES
        if len(vectors[0]) == len(LEARNED_FEATURES)
        else tuple(f"feature_{index}" for index in range(len(vectors[0])))
    )
    return {
        "fold_assignment": folds,
        "probabilities": probabilities,
        "folds": fold_summaries,
        "full_development_model": {
            "feature_names": list(feature_names),
            "intercept": full_model["intercept"],
            "weights": dict(zip(feature_names, full_model["weights"], strict=True)),
            "means": dict(zip(feature_names, full_model["means"], strict=True)),
            "scales": dict(zip(feature_names, full_model["scales"], strict=True)),
        },
    }


def analyze(input_path: Path) -> dict[str, Any]:
    source = json.loads(input_path.read_text(encoding="utf-8"))
    pages = []
    for page in source["pages"]:
        prediction_path = Path(page["prediction"])
        pdf_path = Path(page["source_pdf"])
        features = {
            **markdown_features(prediction_path.read_text(encoding="utf-8")),
            **pdf_features(pdf_path),
        }
        probe = derive_probe(features)
        losses = page_loss(page["metrics"])
        pages.append(
            {
                "id": page["id"],
                "attributes": page.get("attributes", {}),
                "probe_inputs": features,
                "probe": probe,
                "development_gold_losses": losses,
            }
        )

    severe_labels = [page["development_gold_losses"]["max"] >= 0.35 for page in pages]
    risk_scores = [float(page["probe"]["risk_score"]) for page in pages]
    thresholds = {
        str(threshold): binary_metrics(
            severe_labels, [score >= threshold for score in risk_scores]
        )
        for threshold in (1, 2, 3, 4)
    }
    correlations = []
    numeric_names = sorted(pages[0]["probe_inputs"])
    target = [float(page["development_gold_losses"]["max"]) for page in pages]
    for name in numeric_names:
        values = [float(page["probe_inputs"][name]) for page in pages]
        correlation = spearman(values, target)
        if correlation is not None:
            correlations.append({"feature": name, "spearman_max_loss": correlation})
    correlations.sort(key=lambda item: abs(item["spearman_max_loss"]), reverse=True)
    route_counts = Counter(page["probe"]["recommended_route"] for page in pages)
    flag_counts = Counter(
        name
        for page in pages
        for name, active in page["probe"]["flags"].items()
        if active
    )
    vectors = [learned_feature_vector(page["probe_inputs"]) for page in pages]
    learned = cross_validated_logistic(
        [page["id"] for page in pages], vectors, severe_labels
    )
    learned_probabilities = learned.pop("probabilities")
    learned_folds = learned.pop("fold_assignment")
    for page, probability, fold in zip(
        pages, learned_probabilities, learned_folds, strict=True
    ):
        page["development_learned_candidate"] = {
            "out_of_fold_probability": probability,
            "fold": fold,
            "gold_used_at_inference": False,
            "weights_trained_with_development_gold": True,
        }
    learned_thresholds = {
        str(threshold): binary_metrics(
            severe_labels,
            [probability >= threshold for probability in learned_probabilities],
        )
        for threshold in (0.3, 0.5, 0.7)
    }
    flagged = [page for page in pages if page["probe"]["risk_score"] > 0]
    return {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_PROBE_STUDY_V2_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "benchmark": source.get("benchmark"),
        "split": source.get("split"),
        "page_count": len(pages),
        "frozen_holdout_used": False,
        "probe_contract": {
            "runtime_inputs": ["source PDF object structure", "candidate Markdown"],
            "gold_used_at_runtime": False,
            "model_output_confidence_required": False,
            "external_network_required": False,
            "deterministic": True,
        },
        "development_evaluation": {
            "gold_used_for_evaluation_only": True,
            "severe_failure_definition": "maximum available official loss >= 0.35",
            "severe_pages": sum(severe_labels),
            "risk_score_auc": roc_auc(severe_labels, risk_scores),
            "thresholds": thresholds,
            "active_flag_counts": dict(sorted(flag_counts.items())),
            "top_feature_correlations": correlations[:12],
            "learned_candidate": {
                "method": "5-fold stratified out-of-fold regularized logistic regression",
                "feature_names": list(LEARNED_FEATURES),
                "gold_used_for_weight_fitting": True,
                "gold_used_at_candidate_inference": False,
                "out_of_fold_auc": roc_auc(severe_labels, learned_probabilities),
                "thresholds": learned_thresholds,
                **learned,
                "promotion_status": "NOT_PROMOTED_HOLDOUT_REQUIRED",
            },
        },
        "routing_preview": {
            "route_counts": dict(sorted(route_counts.items())),
            "flagged_pages": len(flagged),
            "highest_risk": sorted(
                (
                    {
                        "id": page["id"],
                        "risk_score": page["probe"]["risk_score"],
                        "route": page["probe"]["recommended_route"],
                        "active_flags": [
                            name for name, active in page["probe"]["flags"].items() if active
                        ],
                        "development_max_loss": page["development_gold_losses"]["max"],
                    }
                    for page in flagged
                ),
                key=lambda item: (-item["risk_score"], -item["development_max_loss"]),
            )[:20],
        },
        "pages": pages,
        "inputs": {
            "failure_analysis": str(input_path),
            "v1_overroute_evidence": str(
                ROOT
                / "benchmarks"
                / "reports"
                / "omnidocbench-dev-mineru-gold-free-quality-probes-v1-overroute-20260803.json"
            ),
        },
        "claim_boundary": (
            "The deterministic probes read no Gold. The learned candidate also reads only "
            "probe features at inference, but its weights were fitted and cross-validated on "
            "OmniDocBench development Gold. Both can prioritize experiments only. Neither "
            "proves conversion improvement or promotion readiness; a frozen unseen holdout "
            "and actual alternate-parser outputs are still required."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze deterministic Gold-free PDF quality probes.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = analyze(args.input.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(args.output.resolve()),
                "pages": result["page_count"],
                "severe_pages": result["development_evaluation"]["severe_pages"],
                "auc": result["development_evaluation"]["risk_score_auc"],
                "learned_oof_auc": result["development_evaluation"][
                    "learned_candidate"
                ]["out_of_fold_auc"],
                "routes": result["routing_preview"]["route_counts"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
