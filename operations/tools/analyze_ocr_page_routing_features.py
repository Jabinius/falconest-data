from __future__ import annotations

import argparse
import json
import math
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


CHECKBOXES = "☐☑✓✔□■"


def page_features(document: dict[str, Any]) -> dict[int, dict[str, Any]]:
    outputs = _page_outputs(document)
    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for block in document.get("blocks", []):
        if isinstance(block, dict) and isinstance(block.get("page"), int):
            grouped[int(block["page"])].append(block)
    result = {}
    for page, text in outputs.items():
        blocks = grouped.get(page, [])
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        alpha_lines = [line for line in lines if any(char.isalpha() for char in line)]
        all_caps = sum(
            line.upper() == line and line.lower() != line for line in alpha_lines
        )
        types = Counter(str(block.get("type") or "unknown") for block in blocks)
        result[page] = {
            "normalized_characters": len(normalize_text(text)),
            "lines": len(lines),
            "blocks": len(blocks),
            "tables": types["table"],
            "images": types["image"],
            "formulas": types["formula"],
            "checkbox_characters": sum(text.count(char) for char in CHECKBOXES),
            "all_caps_line_ratio": all_caps / len(alpha_lines) if alpha_lines else 0,
            "review_blocks": sum(bool(block.get("requires_review")) for block in blocks),
            "block_types": dict(types),
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--paddle-document", required=True, type=Path)
    parser.add_argument("--glm-experiment", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest = _read(args.case.resolve() / "manifest.json")
    paddle_document = _read(args.paddle_document.resolve())
    glm_experiment = _read(args.glm_experiment.resolve())
    paddle_outputs = {
        page: normalize_text(text)
        for page, text in _page_outputs(paddle_document).items()
    }
    glm_outputs = {
        int(record["page"]): normalize_text(str(record.get("text") or ""))
        for record in glm_experiment["records"]
    }
    glm_records = {int(record["page"]): record for record in glm_experiment["records"]}
    features = page_features(paddle_document)
    rows = []
    for record in manifest["pages"]:
        page = int(record["page"])
        counts = Counter()
        paddle = paddle_outputs.get(page, "")
        glm = glm_outputs.get(page, "")
        for item in record.get("annotations", []):
            gold = normalize_text(str(item.get("text") or ""))
            if not gold:
                continue
            paddle_strict = gold in paddle
            glm_strict = gold in glm
            counts["spans"] += 1
            counts["paddle_strict"] += int(paddle_strict)
            counts["glm_strict"] += int(glm_strict)
            counts["oracle_strict"] += int(paddle_strict or glm_strict)
            counts["glm_gain"] += int(glm_strict and not paddle_strict)
            counts["glm_loss"] += int(paddle_strict and not glm_strict)
        spans = counts["spans"]
        glm_record = glm_records.get(page, {})
        rows.append(
            {
                "page": page,
                "language": record.get("language"),
                **features.get(page, {}),
                **counts,
                "paddle_strict_recall": counts["paddle_strict"] / spans,
                "glm_strict_recall": counts["glm_strict"] / spans,
                "oracle_strict_recall": counts["oracle_strict"] / spans,
                "net_glm_gain": counts["glm_gain"] - counts["glm_loss"],
                "glm_elapsed_seconds": float(glm_record.get("elapsed_seconds") or 0),
                "glm_output_tokens": int(glm_record.get("output_tokens") or 0),
            }
        )
    report = {
        "schema_version": "ocr-page-routing-feature-analysis-v1",
        "status": "COMPLETED_DEVELOPMENT_DIAGNOSTIC_ONLY",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used_for_diagnosis": True,
        "gold_used_for_future_routing": False,
        "pages": rows,
        "claim_boundary": (
            "Gold benefit fields diagnose feature usefulness but cannot be inputs to the "
            "scheduler. Any scheduler must use only the feature fields preceding score data."
        ),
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
                "by_net_gain": [
                    {
                        "page": row["page"],
                        "language": row["language"],
                        "net_gain": row["net_glm_gain"],
                        "chars": row["normalized_characters"],
                        "tables": row["tables"],
                        "checkboxes": row["checkbox_characters"],
                        "caps": round(row["all_caps_line_ratio"], 3),
                        "seconds": row["glm_elapsed_seconds"],
                    }
                    for row in sorted(
                        rows, key=lambda value: value["net_glm_gain"], reverse=True
                    )
                ],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
