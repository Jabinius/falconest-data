#!/usr/bin/env python3
"""Build a label-blind, provenance-preserving picture candidate bundle.

The bundle deliberately joins model outputs only.  It does not load the image
manifest's captions, reviewer drafts, references, scores, or selections, so it
cannot turn output presence into an accuracy claim.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable


EXPECTED_STATUS = "EXPERIMENTAL_AWAITING_HUMAN_GOLD"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_report(path: Path, experiment: str, expected_count: int) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if report.get("experiment") != experiment:
        raise ValueError(f"{path}: unexpected experiment")
    if report.get("status") != EXPECTED_STATUS:
        raise ValueError(f"{path}: report is not awaiting human Gold")
    if report.get("score_eligible") is not False or report.get("promoted") is not False:
        raise ValueError(f"{path}: report must remain non-scoring and unpromoted")
    if int(report.get("input_count") or 0) != expected_count:
        raise ValueError(f"{path}: expected {expected_count} inputs")
    return report


def keyed(items: list[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in items:
        item_id = str(item.get("id") or "")
        if not item_id or item_id in result:
            raise ValueError(f"{label}: missing or duplicate id")
        result[item_id] = item
    return result


def input_index(report: dict[str, Any]) -> dict[str, str]:
    inputs = keyed(list(report.get("inputs") or []), "inputs")
    return {item_id: str(item.get("image_sha256") or "") for item_id, item in inputs.items()}


def compact_florence(item: dict[str, Any]) -> list[dict[str, Any]]:
    roles = {
        "<MORE_DETAILED_CAPTION>": "caption",
        "<OCR>": "visible_text",
        "<DENSE_REGION_CAPTION>": "dense_regions",
    }
    return [
        {
            "role": roles.get(str(task.get("task")), "unknown"),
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


def build_bundle(
    florence_path: Path,
    glm_path: Path,
    paddle_path: Path,
    expected_count: int = 20,
) -> dict[str, Any]:
    if expected_count < 1:
        raise ValueError("expected_count must be positive")
    specs: list[tuple[str, Path, str, Callable[[dict[str, Any]], list[dict[str, Any]]]]] = [
        (
            "florence-2",
            florence_path.resolve(),
            f"florence-2-picture-semantics-fixed{expected_count}",
            compact_florence,
        ),
        (
            "glm-ocr",
            glm_path.resolve(),
            f"glm-ocr-picture-regions-text-recognition-fixed{expected_count}",
            compact_glm,
        ),
        (
            "paddleocr-vl",
            paddle_path.resolve(),
            f"paddleocr-vl-picture-regions-fixed{expected_count}",
            compact_paddle,
        ),
    ]
    reports = {
        name: load_report(path, experiment, expected_count)
        for name, path, experiment, _ in specs
    }
    input_indexes = {name: input_index(report) for name, report in reports.items()}
    reference = input_indexes["florence-2"]
    if len(reference) != expected_count or any(index != reference for index in input_indexes.values()):
        raise ValueError("candidate reports do not contain the same image ids and hashes")
    if any(not digest for digest in reference.values()):
        raise ValueError("candidate inputs must include image hashes")

    result_indexes = {
        name: keyed(list(report.get("results") or []), f"{name} results")
        for name, report in reports.items()
    }
    if any(set(index) != set(reference) for index in result_indexes.values()):
        raise ValueError("candidate result coverage does not match aligned inputs")
    for name, index in result_indexes.items():
        for item_id, item in index.items():
            if str(item.get("image_sha256") or "") != reference[item_id]:
                raise ValueError(f"{name}: result image hash does not match input for {item_id}")

    items: list[dict[str, Any]] = []
    for item_id, image_sha256 in reference.items():
        candidates = []
        for name, _, _, compactor in specs:
            candidates.append(
                {
                    "provider": name,
                    "model": reports[name].get("model"),
                    "outputs": compactor(result_indexes[name][item_id]),
                }
            )
        items.append(
            {
                "id": item_id,
                "image_sha256": image_sha256,
                "candidates": candidates,
                "selection": None,
                "selection_status": "AWAITING_INDEPENDENT_HUMAN_GOLD",
            }
        )

    return {
        "schema_version": "2.0",
        "status": "CANDIDATES_COLLECTED_AWAITING_GOLD_SELECTION",
        "created_at": datetime.now(UTC).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "automatic_selection_performed": False,
        "gold_or_review_content_loaded": False,
        "reference_manifest_loaded": False,
        "claim_boundary": (
            "This label-blind bundle proves aligned candidate collection and provenance only. "
            "It contains no accuracy score, consensus claim, Gold, reference, or automatic selection."
        ),
        "review_protocol": {
            "stage_1": "reviewers independently transcribe visible content without model candidates",
            "stage_2": "adjudicate the independent drafts into Human Gold",
            "stage_3": "score every frozen provider output against that Gold",
        },
        "sources": [
            {
                "provider": name,
                "path": str(path),
                "sha256": sha256_file(path),
                "experiment": experiment,
                "runtime": reports[name].get("runtime"),
                "output_health": reports[name].get("output_health"),
            }
            for name, path, experiment, _ in specs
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
    parser.add_argument("--expected-count", type=int, default=20)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    bundle = build_bundle(args.florence, args.glm, args.paddle, args.expected_count)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": bundle["status"],
                "items": bundle["item_count"],
                "providers": bundle["candidate_provider_count"],
                "score_eligible": bundle["score_eligible"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
