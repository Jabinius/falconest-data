#!/usr/bin/env python3
"""Join fixed picture-region experiments without selecting a winner.

This creates the provenance-preserving input to a future Gold-scored router. It
never reads review drafts or reference candidates and never treats nonempty
output as correctness.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_experiment(path: Path, expected_experiment: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("experiment") != expected_experiment:
        raise ValueError(f"{path}: unexpected experiment")
    if value.get("status") != "EXPERIMENTAL_AWAITING_HUMAN_GOLD":
        raise ValueError(f"{path}: experiment is not awaiting human Gold")
    if value.get("score_eligible") is not False or value.get("promoted") is not False:
        raise ValueError(f"{path}: candidate must remain non-scoring and unpromoted")
    if int(value.get("input_count") or 0) != 5:
        raise ValueError(f"{path}: expected fixed five inputs")
    return value


def input_index(report: dict[str, Any]) -> dict[str, str]:
    return {
        str(item["id"]): str(item["image_sha256"])
        for item in report.get("inputs", [])
    }


def compact_florence(item: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "role": {
                "<MORE_DETAILED_CAPTION>": "caption",
                "<OCR>": "visible_text",
                "<DENSE_REGION_CAPTION>": "dense_regions",
            }.get(str(task.get("task")), "unknown"),
            "task": task.get("task"),
            "text_or_structure": task.get("parsed"),
            "elapsed_seconds": task.get("elapsed_seconds"),
        }
        for task in item.get("tasks", [])
    ]


def compact_glm(item: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "role": "visible_text",
            "task": "Text Recognition:",
            "text_or_structure": item.get("text", ""),
            "elapsed_seconds": item.get("elapsed_seconds"),
        }
    ]


def compact_paddle(item: dict[str, Any]) -> list[dict[str, Any]]:
    roles = {"OCR:": "visible_text", "Chart Recognition:": "chart_structure"}
    return [
        {
            "role": roles.get(str(task.get("prompt")), "unknown"),
            "task": task.get("prompt"),
            "text_or_structure": task.get("text", ""),
            "elapsed_seconds": task.get("elapsed_seconds"),
        }
        for task in item.get("tasks", [])
    ]


def compact_infinity(item: dict[str, Any]) -> list[dict[str, Any]]:
    structured = item.get("structured_text", "")
    try:
        value: Any = json.loads(structured)
    except (json.JSONDecodeError, TypeError):
        value = structured
    return [
        {
            "role": "document_layout",
            "task": "doc2json",
            "text_or_structure": value,
            "elapsed_seconds": item.get("elapsed_seconds"),
        }
    ]


def build_bundle(
    florence_path: Path,
    glm_path: Path,
    paddle_path: Path,
    infinity_path: Path,
) -> dict[str, Any]:
    specs = [
        ("florence-2", florence_path, "florence-2-picture-semantics-fixed5"),
        ("glm-ocr", glm_path, "glm-ocr-picture-regions-text-recognition-fixed5"),
        ("paddleocr-vl", paddle_path, "paddleocr-vl-picture-regions-fixed5"),
        (
            "infinity-parser2-flash",
            infinity_path,
            "infinity-parser2-flash-picture-regions-doc2json-fixed5",
        ),
    ]
    reports = {
        name: load_experiment(path.resolve(), experiment)
        for name, path, experiment in specs
    }
    indexes = {name: input_index(report) for name, report in reports.items()}
    reference_index = indexes["florence-2"]
    if any(index != reference_index for index in indexes.values()):
        raise ValueError("candidate reports do not contain the same image ids and hashes")

    result_indexes = {
        name: {str(item["id"]): item for item in report.get("results", [])}
        for name, report in reports.items()
    }
    if any(set(index) != set(reference_index) for index in result_indexes.values()):
        raise ValueError("candidate result coverage does not match fixed inputs")

    items = []
    for item_id, image_sha256 in reference_index.items():
        candidates = [
            {
                "provider": "florence-2",
                "model": reports["florence-2"]["model"],
                "outputs": compact_florence(result_indexes["florence-2"][item_id]),
            },
            {
                "provider": "glm-ocr",
                "model": reports["glm-ocr"]["model"],
                "outputs": compact_glm(result_indexes["glm-ocr"][item_id]),
            },
            {
                "provider": "paddleocr-vl",
                "model": reports["paddleocr-vl"]["model"],
                "outputs": compact_paddle(result_indexes["paddleocr-vl"][item_id]),
            },
            {
                "provider": "infinity-parser2-flash",
                "model": reports["infinity-parser2-flash"]["model"],
                "outputs": compact_infinity(
                    result_indexes["infinity-parser2-flash"][item_id]
                ),
            },
        ]
        items.append(
            {
                "id": item_id,
                "image_sha256": image_sha256,
                "candidates": candidates,
                "selection": None,
                "selection_status": "AWAITING_TWO_REVIEWER_GOLD",
            }
        )

    return {
        "schema_version": "1.0",
        "status": "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION",
        "created_at": datetime.now(UTC).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "automatic_selection_performed": False,
        "gold_or_review_content_loaded": False,
        "claim_boundary": (
            "This bundle proves aligned candidate collection and provenance only. "
            "It contains no accuracy score and performs no model or output selection."
        ),
        "sources": [
            {
                "provider": name,
                "path": str(path),
                "sha256": sha256_file(path.resolve()),
                "experiment": experiment,
            }
            for name, path, experiment in specs
        ],
        "item_count": len(items),
        "candidate_provider_count": len(specs),
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--florence", type=Path, required=True)
    parser.add_argument("--glm", type=Path, required=True)
    parser.add_argument("--paddle", type=Path, required=True)
    parser.add_argument("--infinity", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build_bundle(args.florence, args.glm, args.paddle, args.infinity)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "items": result["item_count"],
                "providers": result["candidate_provider_count"],
                "score_eligible": result["score_eligible"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
