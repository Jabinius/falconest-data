from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from typing import Any


SAMPLE_SUFFIX = re.compile(r"^(?P<page>.+)_\[\d+\]$")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sample_page_name(sample_name: str) -> str:
    match = SAMPLE_SUFFIX.match(sample_name)
    return match.group("page") if match else sample_name


def group_sample_scores(
    values: dict[str, Any],
    metric_field: str | None = None,
) -> dict[str, float]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for sample_name, value in values.items():
        if metric_field is not None:
            if not isinstance(value, dict) or metric_field not in value:
                raise TypeError(
                    f"{sample_name} does not contain {metric_field}"
                )
            value = value[metric_field]
        elif isinstance(value, dict):
            raise TypeError(
                f"{sample_name} is an object; metric_field is required"
            )
        grouped[sample_page_name(sample_name)].append(float(value))
    return {name: fmean(scores) for name, scores in grouped.items()}


def worst(
    pages: list[dict[str, Any]],
    metric: str,
    *,
    higher_is_better: bool,
    limit: int = 10,
) -> list[dict[str, Any]]:
    eligible = [page for page in pages if page["metrics"].get(metric) is not None]
    ordered = sorted(
        eligible,
        key=lambda page: float(page["metrics"][metric]),
        reverse=not higher_is_better,
    )
    return [
        {
            "rank": index,
            "id": page["id"],
            "image": page["image"],
            "source_pdf": page["source_pdf"],
            "attributes": page["attributes"],
            "value": page["metrics"][metric],
            "raw_normalized_identical": page["raw_normalized_identical"],
        }
        for index, page in enumerate(ordered[:limit], start=1)
    ]


def grouped_metrics(
    pages: list[dict[str, Any]],
    attribute: str,
) -> dict[str, dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in pages:
        value = page["attributes"].get(attribute)
        labels = value if isinstance(value, list) else [value]
        for label in labels:
            if label is not None:
                buckets[str(label)].append(page)
    result: dict[str, dict[str, Any]] = {}
    for label, members in sorted(buckets.items()):
        metrics: dict[str, Any] = {}
        for name in (
            "text_edit_distance",
            "reading_order_edit_distance",
            "table_teds",
            "formula_cdm",
        ):
            values = [
                float(page["metrics"][name])
                for page in members
                if page["metrics"].get(name) is not None
            ]
            metrics[name] = {
                "mean": fmean(values) if values else None,
                "pages": len(values),
            }
        result[label] = {"page_count": len(members), "metrics": metrics}
    return result


def analyze(
    evaluator_root: Path,
    ground_truth_path: Path,
    merged_experiment_path: Path,
) -> dict[str, Any]:
    metric_files = {
        "text_edit_distance": (
            "predictions_quick_match_text_block_per_page_edit.json"
        ),
        "reading_order_edit_distance": (
            "predictions_quick_match_reading_order_per_page_edit.json"
        ),
        "table_edit_distance": (
            "predictions_quick_match_table_per_page_edit.json"
        ),
        "table_teds_samples": (
            "predictions_quick_match_table_per_table_TEDS.json"
        ),
        "formula_edit_distance": (
            "predictions_quick_match_display_formula_per_page_edit.json"
        ),
        "formula_cdm_samples": (
            "predictions_quick_match_display_formula_per_sample_CDM.json"
        ),
    }
    raw_metrics = {
        name: read_json(evaluator_root / filename)
        for name, filename in metric_files.items()
    }
    for name, values in raw_metrics.items():
        if not isinstance(values, dict):
            raise TypeError(f"{name} must be a JSON object")
    table_teds = group_sample_scores(
        raw_metrics["table_teds_samples"], "TEDS"
    )
    table_structure_teds = group_sample_scores(
        raw_metrics["table_teds_samples"], "TEDS_structure_only"
    )
    formula_cdm = group_sample_scores(raw_metrics["formula_cdm_samples"])

    ground_truth = read_json(ground_truth_path)
    merged = read_json(merged_experiment_path)
    records = {
        str(record["id"]): record
        for record in merged.get("records", [])
        if isinstance(record, dict) and record.get("id")
    }
    pages: list[dict[str, Any]] = []
    missing_raw: list[str] = []
    raw_normalized_differences: list[str] = []
    for item in ground_truth:
        page_info = item["page_info"]
        image_name = str(page_info["image_path"])
        page_id = Path(image_name).stem
        record = records.get(page_id, {})
        output_path = Path(str(record.get("output") or ""))
        raw_path = Path(str(record.get("run_dir") or "")) / "document.md"
        recovery = record.get("recovery")
        if (
            not raw_path.is_file()
            and isinstance(recovery, dict)
            and recovery.get("retry_run_dir")
        ):
            raw_path = (
                Path(str(recovery["retry_run_dir"])) / "document.md"
            )
        raw_hash = sha256(raw_path) if raw_path.is_file() else None
        output_hash = sha256(output_path) if output_path.is_file() else None
        identical = (
            raw_hash is not None
            and output_hash is not None
            and raw_hash == output_hash
        )
        if raw_hash is None:
            missing_raw.append(page_id)
        elif not identical:
            raw_normalized_differences.append(page_id)
        attributes = dict(page_info.get("page_attribute") or {})
        special = attributes.get("special_issue")
        attributes["special_issue"] = (
            list(special)
            if isinstance(special, list)
            else ([] if special is None else [special])
        )
        pages.append(
            {
                "id": page_id,
                "image": image_name,
                "source_pdf": str(record.get("source") or ""),
                "prediction": str(output_path),
                "raw_markdown": str(raw_path),
                "raw_sha256": raw_hash,
                "prediction_sha256": output_hash,
                "raw_normalized_identical": identical,
                "attributes": {
                    "data_source": attributes.get("data_source"),
                    "language": attributes.get("language"),
                    "layout": attributes.get("layout"),
                    "subset": attributes.get("subset"),
                    "special_issue": attributes["special_issue"],
                },
                "metrics": {
                    "text_edit_distance": raw_metrics[
                        "text_edit_distance"
                    ].get(image_name),
                    "reading_order_edit_distance": raw_metrics[
                        "reading_order_edit_distance"
                    ].get(image_name),
                    "table_edit_distance": raw_metrics[
                        "table_edit_distance"
                    ].get(image_name),
                    "table_teds": table_teds.get(image_name),
                    "table_structure_teds": table_structure_teds.get(
                        image_name
                    ),
                    "formula_edit_distance": raw_metrics[
                        "formula_edit_distance"
                    ].get(image_name),
                    "formula_cdm": formula_cdm.get(image_name),
                },
            }
        )

    priority_pages = sorted(
        pages,
        key=lambda page: max(
            float(page["metrics"].get("text_edit_distance") or 0),
            float(page["metrics"].get("reading_order_edit_distance") or 0),
            1 - float(page["metrics"].get("table_teds") or 1),
            1 - float(page["metrics"].get("formula_cdm") or 1),
        ),
        reverse=True,
    )
    priorities = []
    for page in priority_pages[:15]:
        losses = {
            "text": float(page["metrics"].get("text_edit_distance") or 0),
            "reading_order": float(
                page["metrics"].get("reading_order_edit_distance") or 0
            ),
            "table": (
                1 - float(page["metrics"]["table_teds"])
                if page["metrics"].get("table_teds") is not None
                else 0
            ),
            "formula": (
                1 - float(page["metrics"]["formula_cdm"])
                if page["metrics"].get("formula_cdm") is not None
                else 0
            ),
        }
        priorities.append(
            {
                "id": page["id"],
                "image": page["image"],
                "attributes": page["attributes"],
                "dominant_loss": max(losses, key=losses.get),
                "max_loss": max(losses.values()),
                "losses": losses,
                "metrics": page["metrics"],
                "source_pdf": page["source_pdf"],
                "prediction": page["prediction"],
                "raw_normalized_identical": page[
                    "raw_normalized_identical"
                ],
            }
        )

    return {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_FAILURE_ANALYSIS",
        "benchmark": "opendatalab/OmniDocBench v1.7",
        "split": "dev",
        "page_count": len(pages),
        "frozen_holdout_used": False,
        "normalization_audit": {
            "raw_available_pages": len(pages) - len(missing_raw),
            "raw_normalized_identical_pages": sum(
                page["raw_normalized_identical"] for page in pages
            ),
            "missing_raw_pages": missing_raw,
            "different_pages": raw_normalized_differences,
            "interpretation": (
                "Byte-identical raw document.md and official prediction mean "
                "the measured loss was already present before benchmark export."
            ),
        },
        "worst_pages": {
            "text_edit_distance": worst(
                pages, "text_edit_distance", higher_is_better=False
            ),
            "reading_order_edit_distance": worst(
                pages,
                "reading_order_edit_distance",
                higher_is_better=False,
            ),
            "table_teds": worst(
                pages, "table_teds", higher_is_better=True
            ),
            "formula_cdm": worst(
                pages, "formula_cdm", higher_is_better=True
            ),
        },
        "priority_pages": priorities,
        "groups": {
            attribute: grouped_metrics(pages, attribute)
            for attribute in (
                "data_source",
                "language",
                "layout",
                "subset",
                "special_issue",
            )
        },
        "pages": pages,
        "inputs": {
            "evaluator_root": str(evaluator_root.resolve()),
            "ground_truth": str(ground_truth_path.resolve()),
            "ground_truth_sha256": sha256(ground_truth_path),
            "merged_experiment": str(merged_experiment_path.resolve()),
            "merged_experiment_sha256": sha256(merged_experiment_path),
        },
        "claim_boundary": (
            "This is a post-hoc analysis of the fixed development split. "
            "It does not change official metrics, select holdout behavior, "
            "or prove that a proposed repair generalizes."
        ),
        "created_at": datetime.now(UTC).isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("evaluator_root", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("merged_experiment", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = analyze(
        args.evaluator_root.resolve(),
        args.ground_truth.resolve(),
        args.merged_experiment.resolve(),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "pages": report["page_count"],
                "normalization_audit": report["normalization_audit"],
                "top_priority": report["priority_pages"][:5],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
