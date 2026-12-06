from __future__ import annotations

import argparse
import difflib
import html
import json
import re
from pathlib import Path
from typing import Any

from pipeline.util import PROJECT_ROOT, read_json, write_json
from pipeline.validation.gold import evaluate_document_against_gold


def _score(left: str, right: str) -> float:
    return difflib.SequenceMatcher(None, left, right).ratio()


def _comparable_markdown(value: str) -> str:
    value = re.sub(r"!\[[^\]]*]\([^)]*\)", "[IMAGE]", value)
    return re.sub(r"\s+", " ", value).strip()


def compare_runs(
    run_dirs: list[Path],
    report_dir: Path,
    gold_path: Path | None = None,
) -> dict[str, Any]:
    runs = []
    source_hashes = set()
    gold = read_json(gold_path) if gold_path else None
    if gold is not None and not isinstance(gold, dict):
        raise ValueError("Gold annotation must be a JSON object.")
    for path in run_dirs:
        run = read_json(path / "run.json")
        validation = read_json(path / "validation" / "report.json")
        document = read_json(path / "document.json")
        markdown = (path / "document.md").read_text(encoding="utf-8", errors="replace")
        source_hashes.add(run["source_sha256"])
        runs.append(
            {
                "path": str(path),
                "run": run,
                "validation": validation,
                "document": document,
                "markdown": markdown,
                "gold": (
                    evaluate_document_against_gold(document, gold)
                    if gold is not None
                    else None
                ),
            }
        )
    if len(source_hashes) != 1:
        raise ValueError("All compared runs must use the same source SHA-256")
    comparisons = []
    for index, left in enumerate(runs):
        for right in runs[index + 1 :]:
            comparisons.append(
                {
                    "left": left["run"]["run_id"],
                    "right": right["run"]["run_id"],
                    "markdown_similarity": round(
                        _score(
                            _comparable_markdown(left["markdown"]),
                            _comparable_markdown(right["markdown"]),
                        ),
                        6,
                    ),
                    "word_count_delta": (
                        right["validation"]["metrics"]["word_count"]
                        - left["validation"]["metrics"]["word_count"]
                    ),
                    "formula_count_delta": (
                        right["validation"]["metrics"]["formula_count"]
                        - left["validation"]["metrics"]["formula_count"]
                    ),
                    "formula_block_count_delta": (
                        right["validation"]["metrics"].get("formula_block_count", 0)
                        - left["validation"]["metrics"].get("formula_block_count", 0)
                    ),
                    "inline_formula_count_delta": (
                        right["validation"]["metrics"].get("inline_formula_count", 0)
                        - left["validation"]["metrics"].get("inline_formula_count", 0)
                    ),
                    "image_count_delta": (
                        right["validation"]["metrics"].get("image_count", 0)
                        - left["validation"]["metrics"].get("image_count", 0)
                    ),
                    "table_count_delta": (
                        right["validation"]["metrics"].get("table_count", 0)
                        - left["validation"]["metrics"].get("table_count", 0)
                    ),
                    "elapsed_ratio": round(
                        right["run"].get("elapsed_seconds", 0)
                        / max(left["run"].get("elapsed_seconds", 0), 0.001),
                        3,
                    ),
                }
            )
    report = {
        "schema_version": "1.0",
        "source_sha256": next(iter(source_hashes)),
        "runs": [
            {
                "run_id": item["run"]["run_id"],
                "framework": item["run"]["framework"],
                "version": item["run"]["version"],
                "mode": item["run"]["mode"],
                "status": item["run"]["status"],
                "metrics": item["validation"]["metrics"],
                "summary": item["validation"]["summary"],
                "gold": item["gold"],
            }
            for item in runs
        ],
        "comparisons": comparisons,
        "gold_path": str(gold_path) if gold_path else None,
        "caveat": (
            "CER/WER and semantic component accuracy require human-verified gold. "
            "Pairwise similarity is not an accuracy metric."
        ),
    }
    report_dir.mkdir(parents=True, exist_ok=True)
    write_json(report_dir / "comparison.json", report)
    lines = [
        "# Recognition comparison",
        "",
        f"- Source SHA-256: `{report['source_sha256']}`",
        "- CER/WER is reported only when human-verified gold text exists.",
        "",
        "## Runs",
        "",
        "| Run | Framework | Mode | Words | Formula blocks | Inline formulas | Formula parse | Formula canonical | Formula literal | Inline exact | Table cells | Image facts | NL review | CER | WER | Seconds |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in report["runs"]:
        metrics = item["metrics"]
        gold_metrics = item.get("gold") or {}
        text_metrics = gold_metrics.get("text") or {}
        formula_metrics = gold_metrics.get("formulas") or {}
        table_metrics = gold_metrics.get("tables") or {}
        image_metrics = gold_metrics.get("images") or {}
        lines.append(
            f"| {item['run_id']} | {item['framework']} {item['version']} | {item['mode']} | "
            f"{metrics['word_count']} | {metrics.get('formula_block_count', metrics['formula_count'])} | "
            f"{metrics.get('inline_formula_count', 'n/a')} | "
            f"{metrics['katex_pass_rate']} | "
            f"{formula_metrics.get('exact_rate', 'n/a')} | "
            f"{formula_metrics.get('literal_exact_rate', 'n/a')} | "
            f"{formula_metrics.get('inline_exact_rate', 'n/a')} | "
            f"{table_metrics.get('cell_exact_rate', 'n/a')} | "
            f"{image_metrics.get('required_fact_recall', 'n/a')} | "
            f"{metrics.get('natural_language_review_rate', 'n/a')} | "
            f"{text_metrics.get('cer', 'n/a')} | {text_metrics.get('wer', 'n/a')} | "
            f"{next(run['run'].get('elapsed_seconds', 0) for run in runs if run['run']['run_id'] == item['run_id']):.3f} |"
        )
    lines.extend(["", "## Pairwise differences", "", "| Left | Right | Markdown similarity | Word delta | Formula delta | Time ratio |", "|---|---|---:|---:|---:|---:|"])
    for item in comparisons:
        lines.append(
            f"| {item['left']} | {item['right']} | {item['markdown_similarity']:.3f} | "
            f"{item['word_count_delta']} | {item['formula_count_delta']} | {item['elapsed_ratio']:.3f} |"
        )
    (report_dir / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = "".join(
        f"<tr><td>{html.escape(item['left'])}</td><td>{html.escape(item['right'])}</td>"
        f"<td>{item['markdown_similarity']}</td><td>{item['word_count_delta']}</td>"
        f"<td>{item['formula_count_delta']}</td><td>{item['elapsed_ratio']}</td></tr>"
        for item in comparisons
    )
    (report_dir / "comparison.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Comparison</title>"
        "<h1>Recognition comparison</h1><table border='1' cellspacing='0' cellpadding='6'>"
        "<tr><th>Left</th><th>Right</th><th>Similarity</th><th>Word delta</th>"
        f"<th>Formula delta</th><th>Time ratio</th></tr>{rows}</table>",
        encoding="utf-8",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--gold", type=Path)
    args = parser.parse_args()
    compare_runs(
        [item.resolve() for item in args.runs],
        args.report_dir.resolve(),
        args.gold.resolve() if args.gold else None,
    )
    print(args.report_dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
