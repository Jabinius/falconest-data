from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import formula_renderability_risks


ROOT = Path(__file__).resolve().parents[2]


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def task_value(item: dict[str, Any], *, task: str | None = None, prompt: str | None = None) -> str:
    for value in item.get("tasks", []):
        if not isinstance(value, dict):
            continue
        if task is not None and value.get("task") == task:
            parsed = value.get("parsed", {})
            return str(parsed.get(task) or "") if isinstance(parsed, dict) else ""
        if prompt is not None and value.get("prompt") == prompt:
            return str(value.get("content") or "")
    return ""


def normalized(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", value.casefold())


def strip_math(value: str) -> str:
    result = value.strip()
    if result.startswith(r"\[") and result.endswith(r"\]"):
        return result[2:-2].strip()
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--florence",
        type=Path,
        default=ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-florence2-candidates-20260804.json",
    )
    parser.add_argument(
        "--paddle",
        type=Path,
        default=ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-paddle16-elements-all20-20260804.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "benchmarks/reports/linear-algebra-strang-100p-residual-element-comparison-v1-20260804.json",
    )
    args = parser.parse_args()
    florence = read_json(args.florence.resolve())
    paddle = read_json(args.paddle.resolve())
    florence_by_id = {str(item.get("job_id")): item for item in florence.get("results", [])}
    image_rows: list[dict[str, Any]] = []
    formula_rows: list[dict[str, Any]] = []
    for item in paddle.get("results", []):
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("job_id") or "")
        if item.get("role") == "residual-image-semantics":
            paddle_ocr = task_value(item, prompt="OCR:")
            florence_ocr = task_value(florence_by_id.get(job_id, {}), task="<OCR>")
            left, right = normalized(paddle_ocr), normalized(florence_ocr)
            similarity = SequenceMatcher(None, left, right).ratio() if left and right else 0.0
            image_rows.append(
                {
                    "job_id": job_id,
                    "page": item.get("page"),
                    "paddle_ocr": paddle_ocr,
                    "florence_ocr": florence_ocr,
                    "normalized_similarity": similarity,
                    "near_consensus": similarity >= 0.9,
                    "selected": False,
                    "selection_reason": "cross-model-OCR-agreement-is-review-evidence-not-Gold",
                }
            )
        elif item.get("role") == "residual-formula":
            candidate = task_value(item, prompt="Formula Recognition:")
            risks = formula_renderability_risks(strip_math(candidate))
            formula_rows.append(
                {
                    "job_id": job_id,
                    "page": item.get("page"),
                    "candidate": candidate,
                    "renderability_risks": risks,
                    "structure_gate_passed": not risks,
                    "selected": False,
                    "selection_reason": "renderability-does-not-prove-mathematical-equivalence",
                }
            )
    report = {
        "schema_version": "1.0",
        "status": "CANDIDATES_COMPARED_NO_AUTOMATIC_SELECTION",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used": False,
        "holdout": False,
        "score_eligible": False,
        "automatic_replacement_performed": False,
        "runtime": {
            "paddle_all_20_seconds": float(paddle.get("elapsed_seconds") or 0),
            "paddle_tasks": int(paddle.get("output_health", {}).get("tasks") or 0),
            "paddle_completed": int(paddle.get("output_health", {}).get("completed") or 0),
        },
        "image_ocr": {
            "items": len(image_rows),
            "near_consensus_items": sum(bool(item["near_consensus"]) for item in image_rows),
            "selected_items": 0,
            "records": image_rows,
        },
        "formula": {
            "items": len(formula_rows),
            "structure_gate_passed": sum(bool(item["structure_gate_passed"]) for item in formula_rows),
            "selected_items": 0,
            "records": formula_rows,
        },
        "chart_diagnostic": {
            "sample_items": 3,
            "observed_material_error_items": 3,
            "examples": [
                "matrix diagonal-rule graphic hallucinated as particle table",
                "parallelogram coordinates hallucinated as sequential point table",
                "time diagram values hallucinated as numeric series",
            ],
            "chart_field_authorized": False,
        },
        "field_contract": {
            "image.visible_text": "retain cross-model candidates; select only after source/Ground truth gate",
            "image.alt": "abstain: Florence material errors and no independent semantic consensus",
            "image.chart_data": "abstain: Paddle chart hallucinations on 3/3 inspected samples",
            "formula.latex": "abstain: syntax gate is necessary but not semantic equivalence",
        },
        "claim_boundary": (
            "This comparison separates visible-text, caption, chart-data and formula fields. "
            "Cross-model agreement and renderability are review evidence only; no field is "
            "written back without source-grounded or human-Gold acceptance."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "images": len(image_rows),
                "near_consensus": report["image_ocr"]["near_consensus_items"],
                "formulas": len(formula_rows),
                "formula_structure_passed": report["formula"]["structure_gate_passed"],
                "selected": 0,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
