from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _page_outputs,
    _read,
    normalize_text,
)


def _lines(text: str) -> list[str]:
    result = []
    seen: set[str] = set()
    for raw in text.splitlines():
        value = re.sub(r"^\s{0,3}(?:#{1,6}|[-*+] |\d+[.)] )\s*", "", raw).strip()
        normalized = normalize_text(value)
        if len(normalized) < 2 or normalized in seen:
            continue
        seen.add(normalized)
        result.append(value)
    return result


def merge_page(paddle_text: str, glm_text: str, threshold: float) -> dict[str, Any]:
    paddle_lines = _lines(paddle_text)
    glm_lines = _lines(glm_text)
    paddle_normalized = [normalize_text(line) for line in paddle_lines]
    paddle_joined = normalize_text(paddle_text)
    appended: list[str] = []
    skipped_contained = 0
    skipped_fuzzy = 0
    for line in glm_lines:
        normalized = normalize_text(line)
        if normalized in paddle_joined:
            skipped_contained += 1
            continue
        similarity = max(
            (
                SequenceMatcher(None, normalized, candidate, autojunk=False).ratio()
                for candidate in paddle_normalized
            ),
            default=0.0,
        )
        if similarity >= threshold:
            skipped_fuzzy += 1
            continue
        appended.append(line)
    return {
        "paddle_text": paddle_text,
        "glm_text": glm_text,
        "appended_lines": appended,
        "merged_text": "\n".join([paddle_text, *appended]).strip(),
        "counts": {
            "paddle_lines": len(paddle_lines),
            "glm_lines": len(glm_lines),
            "appended_lines": len(appended),
            "skipped_contained": skipped_contained,
            "skipped_fuzzy": skipped_fuzzy,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--paddle-document", required=True, type=Path)
    parser.add_argument("--glm-experiment", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--threshold", action="append", type=float, default=[]
    )
    args = parser.parse_args()
    thresholds = args.threshold or [0.9, 0.95, 0.98, 1.0]
    if any(not 0 < value <= 1 for value in thresholds):
        raise ValueError("thresholds must be in (0, 1]")
    paddle_document = _read(args.paddle_document.resolve())
    glm_experiment = _read(args.glm_experiment.resolve())
    paddle_outputs = _page_outputs(paddle_document)
    glm_outputs = {
        int(record["page"]): str(record.get("text") or "")
        for record in glm_experiment["records"]
        if record.get("status") == "COMPLETED"
    }
    profiles = []
    for threshold in thresholds:
        pages = [
            {
                "page": page,
                **merge_page(
                    paddle_outputs.get(page, ""),
                    glm_outputs.get(page, ""),
                    threshold,
                ),
            }
            for page in sorted(glm_outputs)
        ]
        profiles.append(
            {
                "name": f"line-dedup-{threshold:.2f}",
                "similarity_threshold": threshold,
                "pages": pages,
                "totals": {
                    key: sum(int(page["counts"][key]) for page in pages)
                    for key in pages[0]["counts"]
                }
                if pages
                else {},
            }
        )
    result = {
        "schema_version": "gold-free-ocr-text-fusion-v1",
        "status": "COMPLETED_CANDIDATES_NOT_PROMOTED",
        "created_at": datetime.now(UTC).isoformat(),
        "paddle_document": str(args.paddle_document.resolve()),
        "glm_experiment": str(args.glm_experiment.resolve()),
        "policy": {
            "gold_used": False,
            "primary": "PaddleOCR-VL structured page text",
            "supplement": "GLM-OCR whole-page text lines",
            "selection": (
                "Append GLM lines unless their normalized text is contained in the Paddle "
                "page or reaches the profile's SequenceMatcher similarity threshold."
            ),
            "semantic_replacement": False,
            "requires_review": True,
        },
        "profiles": profiles,
        "claim_boundary": (
            "Line supplements can improve omission recall but may duplicate or reorder text. "
            "No profile is eligible for promotion until scored on development data and then "
            "verified on a frozen holdout without retuning."
        ),
    }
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
                "profiles": [
                    {"name": item["name"], **item["totals"]}
                    for item in profiles
                ],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
