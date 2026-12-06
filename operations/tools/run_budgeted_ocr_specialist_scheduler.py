from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _page_outputs,
    _read,
    normalize_text,
)
from operations.tools.run_gold_free_ocr_text_fusion import merge_page


def _end_to_end_seconds(run: dict[str, Any]) -> float:
    started = datetime.fromisoformat(str(run["started_at"]))
    finished = datetime.fromisoformat(str(run["finished_at"]))
    return (finished - started).total_seconds()


def schedule(
    *,
    paddle_document: dict[str, Any],
    paddle_run: dict[str, Any],
    glm_experiment: dict[str, Any],
    glm_calibration_experiment: dict[str, Any] | None = None,
    hard_seconds_per_100_pages: float = 1800.0,
    reserve_ratio: float = 0.10,
    per_page_safety_factor: float = 1.10,
    merge_threshold: float = 0.98,
) -> dict[str, Any]:
    page_count = int(paddle_document.get("source", {}).get("page_count") or 0)
    if page_count <= 0:
        raise ValueError("Paddle document page count is missing")
    paddle_outputs = _page_outputs(paddle_document)
    glm_records = {
        int(record["page"]): record
        for record in glm_experiment.get("records", [])
        if record.get("status") == "COMPLETED"
    }
    if not glm_records:
        raise ValueError("GLM calibration records are missing")
    scaled_hard_budget = hard_seconds_per_100_pages * page_count / 100
    reserve_seconds = scaled_hard_budget * reserve_ratio
    paddle_seconds = _end_to_end_seconds(paddle_run)
    model_load_seconds = float(
        glm_experiment.get("runtime", {}).get("model_load_seconds") or 0
    )
    calibration = glm_calibration_experiment or glm_experiment
    calibration_records = [
        record
        for record in calibration.get("records", [])
        if record.get("status") == "COMPLETED"
    ]
    if not calibration_records:
        raise ValueError("GLM calibration timing records are missing")
    maximum_observed_page_seconds = max(
        float(record.get("elapsed_seconds") or 0) for record in calibration_records
    )
    conservative_page_seconds = (
        maximum_observed_page_seconds * per_page_safety_factor
    )
    specialist_allowance = max(
        0.0,
        scaled_hard_budget
        - reserve_seconds
        - paddle_seconds
        - model_load_seconds,
    )
    page_cap = min(
        len(glm_records),
        math.floor(specialist_allowance / conservative_page_seconds),
    )
    ranked = sorted(
        (
            {
                "page": page,
                "normalized_characters": len(normalize_text(text)),
            }
            for page, text in paddle_outputs.items()
            if page in glm_records
        ),
        key=lambda item: (item["normalized_characters"], item["page"]),
    )
    selected = ranked[:page_cap]
    selected_pages = {int(item["page"]) for item in selected}
    pages = []
    for page in sorted(paddle_outputs):
        paddle_text = paddle_outputs[page]
        if page in selected_pages:
            merged = merge_page(
                paddle_text,
                str(glm_records[page].get("text") or ""),
                merge_threshold,
            )
        else:
            merged = {
                "paddle_text": paddle_text,
                "glm_text": "",
                "appended_lines": [],
                "merged_text": paddle_text,
                "counts": {
                    "paddle_lines": len(paddle_text.splitlines()),
                    "glm_lines": 0,
                    "appended_lines": 0,
                    "skipped_contained": 0,
                    "skipped_fuzzy": 0,
                },
            }
        pages.append(
            {
                "page": page,
                "selected_for_glm": page in selected_pages,
                **merged,
            }
        )
    replay_glm_seconds = sum(
        float(glm_records[page].get("elapsed_seconds") or 0)
        for page in selected_pages
    )
    replay_total_seconds = paddle_seconds + model_load_seconds + replay_glm_seconds
    conservative_total_seconds = (
        paddle_seconds
        + model_load_seconds
        + page_cap * conservative_page_seconds
        + reserve_seconds
    )
    return {
        "schema_version": "budgeted-ocr-specialist-scheduler-v1",
        "status": "COMPLETED_DEVELOPMENT_REPLAY_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "policy": {
            "name": "lowest-paddle-normalized-character-count-first-v1",
            "gold_used": False,
            "unselected_pages_keep_paddle": True,
            "hard_seconds_per_100_pages": hard_seconds_per_100_pages,
            "reserve_ratio": reserve_ratio,
            "per_page_safety_factor": per_page_safety_factor,
            "merge_threshold": merge_threshold,
            "ranking_tie_breaker": "ascending page number",
        },
        "budget": {
            "page_count": page_count,
            "scaled_hard_budget_seconds": scaled_hard_budget,
            "reserve_seconds": reserve_seconds,
            "paddle_end_to_end_seconds": paddle_seconds,
            "glm_model_load_seconds": model_load_seconds,
            "maximum_observed_glm_page_seconds": maximum_observed_page_seconds,
            "conservative_glm_page_seconds": conservative_page_seconds,
            "specialist_allowance_seconds": specialist_allowance,
            "page_cap": page_cap,
            "replay_glm_seconds": replay_glm_seconds,
            "replay_component_sum_seconds": replay_total_seconds,
            "conservative_total_with_reserve_seconds": conservative_total_seconds,
            "conservative_within_scaled_budget": (
                conservative_total_seconds <= scaled_hard_budget
            ),
            "extrapolated_conservative_seconds_per_100_pages": (
                conservative_total_seconds / page_count * 100
            ),
        },
        "ranking": ranked,
        "selected_pages": sorted(selected_pages),
        "unselected_pages": sorted(set(paddle_outputs) - selected_pages),
        "pages": pages,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "This is a replay using separately measured Paddle and GLM components, not a "
            "fresh integrated wall-clock run. The conservative bound uses the maximum GLM "
            "page in this development sample and may not bound unseen pages."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--paddle-document", required=True, type=Path)
    parser.add_argument("--paddle-run", required=True, type=Path)
    parser.add_argument("--glm-experiment", required=True, type=Path)
    parser.add_argument("--glm-calibration", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    glm_experiment = _read(args.glm_experiment.resolve() / "experiment.json")
    glm_calibration = (
        _read(args.glm_calibration.resolve() / "experiment.json")
        if args.glm_calibration
        else glm_experiment
    )
    result = schedule(
        paddle_document=_read(args.paddle_document.resolve()),
        paddle_run=_read(args.paddle_run.resolve()),
        glm_experiment=glm_experiment,
        glm_calibration_experiment=glm_calibration,
    )
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "selected_pages": result["selected_pages"],
                "budget": result["budget"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
