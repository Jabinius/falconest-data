from __future__ import annotations

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from pipeline.fusion.residual_fields import _token_f1


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def normalized(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", value.casefold())


def is_text_leak(ocr: str, text: str) -> tuple[bool, float, float, bool]:
    left, right = normalized(ocr), normalized(text)
    similarity = SequenceMatcher(None, left, right).ratio() if left and right else 0.0
    token_f1 = _token_f1(ocr, text)
    containment = bool(left and right and (left in right or right in left) and min(len(left), len(right)) >= 4)
    return bool(similarity >= 0.9 or token_f1 >= 0.85 or containment), similarity, token_f1, containment


def task_by_block(report: dict[str, Any], prompt: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in report.get("results", []):
        if not isinstance(item, dict):
            continue
        for task in item.get("tasks", []):
            if isinstance(task, dict) and task.get("prompt") == prompt:
                values[str(item.get("block_id") or "")] = str(task.get("content") or "").strip()
                break
    return values


def summarize(
    document: dict[str, Any],
    plan: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    blocks = {
        str(block.get("id") or ""): block
        for block in document.get("blocks", [])
        if isinstance(block, dict)
    }
    before_ocr = task_by_block(before, "OCR:")
    after_ocr = task_by_block(after, "OCR:")
    after_chart = task_by_block(after, "Chart Recognition:")
    records: list[dict[str, Any]] = []
    for job in plan.get("region_jobs", []):
        if not isinstance(job, dict) or not job.get("excluded_text_regions"):
            continue
        block_id = str(job.get("block_id") or "")
        excluded_texts: list[str] = []
        excluded_ids: list[str] = []
        for exclusion in job.get("excluded_text_regions", []):
            if not isinstance(exclusion, dict):
                continue
            excluded_id = str(exclusion.get("block_id") or "")
            excluded = blocks.get(excluded_id, {})
            narration = excluded.get("natural_language")
            text = str(
                excluded.get("text")
                or excluded.get("markdown")
                or (narration.get("text") if isinstance(narration, dict) else "")
                or ""
            ).strip()
            if text:
                excluded_ids.append(excluded_id)
                excluded_texts.append(text)
        reference = " ".join(excluded_texts)
        old_leak, old_similarity, old_f1, old_containment = is_text_leak(
            before_ocr.get(block_id, ""), reference
        )
        new_leak, new_similarity, new_f1, new_containment = is_text_leak(
            after_ocr.get(block_id, ""), reference
        )
        records.append(
            {
                "job_id": job.get("job_id"),
                "page": job.get("page"),
                "block_id": block_id,
                "excluded_block_ids": excluded_ids,
                "before": {
                    "ocr": before_ocr.get(block_id, ""),
                    "text_leak": old_leak,
                    "similarity": old_similarity,
                    "token_f1": old_f1,
                    "containment": old_containment,
                },
                "after": {
                    "ocr": after_ocr.get(block_id, ""),
                    "text_leak": new_leak,
                    "similarity": new_similarity,
                    "token_f1": new_f1,
                    "containment": new_containment,
                    "chart_candidate": after_chart.get(block_id, ""),
                    "chart_selected": False,
                },
            }
        )
    old_leaks = sum(bool(item["before"]["text_leak"]) for item in records)
    new_leaks = sum(bool(item["after"]["text_leak"]) for item in records)
    return {
        "schema_version": "falconest-residual-decontamination-1.0",
        "status": "DIAGNOSTIC_INPUT_DECONTAMINATION_NOT_SEMANTIC_ACCEPTANCE",
        "records": records,
        "summary": {
            "changed_jobs": len(records),
            "before_text_leaks": old_leaks,
            "after_text_leaks": new_leaks,
            "eliminated_text_leaks": max(0, old_leaks - new_leaks),
            "chart_candidates": sum(bool(item["after"]["chart_candidate"]) for item in records),
            "chart_fields_selected": 0,
            "changed_jobs_elapsed_seconds": float(after.get("elapsed_seconds") or 0),
            "gold_used": False,
            "holdout": False,
            "promoted": False,
        },
        "claim_boundary": (
            "This same-model before/after diagnostic proves removal of OCR text duplicated by "
            "overlapping main-parser blocks. It does not prove chart or image semantic accuracy."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--document", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--after", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = summarize(*(read_json(path.resolve()) for path in (args.document, args.plan, args.before, args.after)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
