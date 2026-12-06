from __future__ import annotations

import argparse
import json
from pathlib import Path


def _number(data: dict, *path: str) -> int | float | None:
    value: object = data
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value if isinstance(value, (int, float)) else None


def _block_if_higher(
    blocking: list[str],
    baseline: dict,
    candidate: dict,
    path: tuple[str, ...],
    label: str,
) -> None:
    before = _number(baseline, *path)
    after = _number(candidate, *path)
    if before is not None and after is not None and after > before:
        blocking.append(f"{label} regressed from {before:.6f} to {after:.6f}.")


def _block_if_lower(
    blocking: list[str],
    baseline: dict,
    candidate: dict,
    path: tuple[str, ...],
    label: str,
) -> None:
    before = _number(baseline, *path)
    after = _number(candidate, *path)
    if before is not None and after is not None and after < before:
        blocking.append(f"{label} regressed from {before:.6f} to {after:.6f}.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    comparison = json.loads(args.comparison.read_text(encoding="utf-8"))
    baseline, candidate = comparison["runs"][:2]
    blocking = []
    warnings = []
    if candidate.get("status") not in {"COMPLETED", "NEEDS_REVIEW"}:
        blocking.append(f"Candidate run status is {candidate.get('status')!r}.")
    if candidate["summary"]["fail"]:
        blocking.append("Candidate has deterministic validation failures.")
    base_formula = baseline["metrics"].get("katex_pass_rate")
    candidate_formula = candidate["metrics"].get("katex_pass_rate")
    if (
        base_formula is not None
        and candidate_formula is not None
        and candidate_formula < base_formula
    ):
        blocking.append("Formula rendering pass rate regressed.")
    baseline_gold = baseline.get("gold")
    candidate_gold = candidate.get("gold")
    if isinstance(baseline_gold, dict) and isinstance(candidate_gold, dict):
        for path, label in (
            (("text", "cer"), "Gold CER"),
            (("text", "wer"), "Gold WER"),
            (("blocks", "type_sequence_error_rate"), "Block sequence error rate"),
            (("images", "forbidden_fact_hits"), "Forbidden image-fact hits"),
        ):
            _block_if_higher(blocking, baseline_gold, candidate_gold, path, label)
        for path, label in (
            (("formulas", "exact_rate"), "Formula canonical exact rate"),
            (("formulas", "literal_exact_rate"), "Formula literal exact rate"),
            (("formulas", "inline_exact_rate"), "Inline-formula exact rate"),
            (("tables", "cell_exact_rate"), "Table cell exact rate"),
            (("images", "required_fact_recall"), "Image required-fact recall"),
        ):
            _block_if_lower(blocking, baseline_gold, candidate_gold, path, label)
    else:
        warnings.append(
            "No human-verified gold was supplied; pairwise similarity cannot prove accuracy."
        )
    for metric, label in (
        ("represented_page_count", "Represented page count"),
        ("bbox_coverage", "Bounding-box coverage"),
        ("image_description_coverage", "Image-description coverage"),
        ("table_structure_coverage", "Table-structure coverage"),
        ("natural_language_coverage", "Natural-language coverage"),
    ):
        baseline_value = baseline["metrics"].get(metric)
        candidate_value = candidate["metrics"].get(metric)
        if (
            isinstance(baseline_value, (int, float))
            and isinstance(candidate_value, (int, float))
            and candidate_value < baseline_value
        ):
            warnings.append(
                f"{label} regressed from {baseline_value:.3f} "
                f"to {candidate_value:.3f}."
            )
    pair = comparison["comparisons"][0]
    if pair["elapsed_ratio"] > 1.5:
        warnings.append(
            f"Candidate runtime is {pair['elapsed_ratio']:.2f}x the baseline."
        )
    accuracy_improvements = []
    if isinstance(baseline_gold, dict) and isinstance(candidate_gold, dict):
        for path, direction in (
            (("text", "cer"), "lower"),
            (("text", "wer"), "lower"),
            (("formulas", "exact_rate"), "higher"),
            (("formulas", "inline_exact_rate"), "higher"),
            (("tables", "cell_exact_rate"), "higher"),
            (("images", "required_fact_recall"), "higher"),
        ):
            before = _number(baseline_gold, *path)
            after = _number(candidate_gold, *path)
            if before is None or after is None:
                continue
            if (direction == "lower" and after < before) or (
                direction == "higher" and after > before
            ):
                accuracy_improvements.append(".".join(path))
    if blocking:
        recommendation = "DO_NOT_PROMOTE"
    elif not accuracy_improvements:
        recommendation = "EXPAND_TESTS_NO_MEASURABLE_QUALITY_GAIN"
    else:
        recommendation = "REVIEW_FOR_PROMOTION"
    lines = [
        "# Framework upgrade report",
        "",
        f"- Baseline: `{baseline['framework']} {baseline['version']}`",
        f"- Candidate: `{candidate['framework']} {candidate['version']}`",
        f"- Recommendation: **{recommendation}**",
        "",
        "## Blocking findings",
        "",
        *(f"- {item}" for item in blocking or ["None."]),
        "",
        "## Warnings",
        "",
        *(f"- {item}" for item in warnings or ["None."]),
        "",
        "## Metric differences",
        "",
        f"- Markdown similarity: {pair['markdown_similarity']}",
        f"- Word count delta: {pair['word_count_delta']}",
        f"- Formula count delta: {pair['formula_count_delta']}",
        f"- Runtime ratio: {pair['elapsed_ratio']}",
        f"- Measurable Gold improvements: {', '.join(accuracy_improvements) or 'none'}",
        "",
        "Promotion remains a manual registry change.",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
