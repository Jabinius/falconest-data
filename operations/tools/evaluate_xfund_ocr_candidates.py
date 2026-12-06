from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _longest_contiguous_ratio,
    _page_outputs,
    _read,
    normalize_text,
)


def _matches(gold: str, output: str) -> tuple[bool, bool]:
    strict = gold in output
    fuzzy = strict or _longest_contiguous_ratio(gold, output) >= 0.9
    return strict, fuzzy


def evaluate(
    manifest: dict[str, Any],
    paddle_document: dict[str, Any],
    glm_experiment: dict[str, Any],
) -> dict[str, Any]:
    paddle_outputs = {
        page: normalize_text(text)
        for page, text in _page_outputs(paddle_document).items()
    }
    glm_outputs = {
        int(record["page"]): normalize_text(str(record.get("text") or ""))
        for record in glm_experiment["records"]
        if record.get("status") == "COMPLETED"
    }
    totals: dict[str, Counter[str]] = defaultdict(Counter)
    disagreements: list[dict[str, Any]] = []
    for page_record in manifest["pages"]:
        if page_record.get("kind") not in {None, "scan"}:
            continue
        page = int(page_record["page"])
        language = str(page_record.get("language") or "unknown")
        paddle = paddle_outputs.get(page, "")
        glm = glm_outputs.get(page, "")
        for item in page_record.get("annotations", []):
            text = str(item.get("text") or "")
            gold = normalize_text(text)
            if not gold:
                continue
            paddle_strict, paddle_fuzzy = _matches(gold, paddle)
            glm_strict, glm_fuzzy = _matches(gold, glm)
            for key in ("__all__", f"language:{language}"):
                total = totals[key]
                total["spans"] += 1
                total["paddle_strict"] += int(paddle_strict)
                total["paddle_fuzzy_90"] += int(paddle_fuzzy)
                total["glm_strict"] += int(glm_strict)
                total["glm_fuzzy_90"] += int(glm_fuzzy)
                total["strict_oracle_union"] += int(paddle_strict or glm_strict)
                total["fuzzy_90_oracle_union"] += int(paddle_fuzzy or glm_fuzzy)
                total["paddle_only_strict"] += int(
                    paddle_strict and not glm_strict
                )
                total["glm_only_strict"] += int(glm_strict and not paddle_strict)
            if paddle_strict != glm_strict:
                disagreements.append(
                    {
                        "page": page,
                        "language": language,
                        "label": str(item.get("label") or "other"),
                        "text": text,
                        "paddle_strict": paddle_strict,
                        "glm_strict": glm_strict,
                    }
                )

    def rates(count: Counter[str]) -> dict[str, Any]:
        spans = count["spans"]
        return {
            **count,
            **{
                f"{name}_recall": count[name] / spans if spans else None
                for name in (
                    "paddle_strict",
                    "paddle_fuzzy_90",
                    "glm_strict",
                    "glm_fuzzy_90",
                    "strict_oracle_union",
                    "fuzzy_90_oracle_union",
                )
            },
        }

    runtime = glm_experiment.get("runtime", {})
    selected_pages = len(glm_experiment.get("selected_pages", []))
    inference_seconds = float(runtime.get("elapsed_seconds") or 0)
    model_load_seconds = float(runtime.get("model_load_seconds") or 0)
    return {
        "overall": rates(totals["__all__"]),
        "groups": {
            key: rates(value)
            for key, value in sorted(totals.items())
            if key != "__all__"
        },
        "disagreements": disagreements,
        "glm_runtime": {
            "pages": selected_pages,
            "inference_seconds": inference_seconds,
            "model_load_seconds": model_load_seconds,
            "total_seconds": inference_seconds + model_load_seconds,
            "extrapolated_total_seconds_per_100_pages": (
                (inference_seconds / selected_pages * 100) + model_load_seconds
                if selected_pages
                else None
            ),
            "within_1800_second_budget_by_linear_extrapolation": (
                (inference_seconds / selected_pages * 100) + model_load_seconds
                < 1800
                if selected_pages
                else False
            ),
            "peak_vram_bytes": int(runtime.get("peak_vram_bytes") or 0),
        },
        "oracle_deployable": False,
        "claim_boundary": (
            "Oracle union reads Gold and is only an upper bound on complementarity. It cannot "
            "select output spans in production. Runtime is a ten-page linear extrapolation, "
            "not a measured 100-page conversion."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--paddle-run", required=True, type=Path)
    parser.add_argument("--glm-experiment", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(
        _read(args.case.resolve() / "manifest.json"),
        _read(args.paddle_run.resolve() / "document.json"),
        _read(args.glm_experiment.resolve() / "experiment.json"),
    )
    report = {
        "schema_version": "xfund-ocr-candidate-comparison-v1",
        "status": "COMPLETED_DEVELOPMENT_ORACLE_NOT_DEPLOYABLE",
        "created_at": datetime.now(UTC).isoformat(),
        "case": str(args.case.resolve()),
        "paddle_run": str(args.paddle_run.resolve()),
        "glm_experiment": str(args.glm_experiment.resolve()),
        "holdout": False,
        "gold_used_for_scoring": True,
        "gold_used_for_generation": False,
        **result,
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "overall": report["overall"],
                "glm_runtime": report["glm_runtime"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
