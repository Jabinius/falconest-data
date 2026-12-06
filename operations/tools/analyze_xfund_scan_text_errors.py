from __future__ import annotations

import argparse
import json
import unicodedata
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


def _length_bin(length: int) -> str:
    if length <= 4:
        return "01-04"
    if length <= 12:
        return "05-12"
    if length <= 30:
        return "13-30"
    return "31+"


def _features(text: str) -> list[str]:
    result = []
    if any(character.isdigit() for character in text):
        result.append("contains_digit")
    if any(unicodedata.combining(character) for character in unicodedata.normalize("NFD", text)):
        result.append("contains_diacritic")
    if any(unicodedata.category(character).startswith("P") for character in text):
        result.append("contains_punctuation")
    if any(character in "☐☑✓✔□■" for character in text):
        result.append("contains_checkbox")
    if text.isupper() and any(character.isalpha() for character in text):
        result.append("all_caps")
    return result or ["plain"]


def analyze(manifest: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    outputs = _page_outputs(document)
    groups: dict[str, Counter[str]] = defaultdict(Counter)
    misses: list[dict[str, Any]] = []
    for page_record in manifest["pages"]:
        if page_record.get("kind") != "scan" and "kind" in page_record:
            continue
        page = int(page_record["page"])
        output = normalize_text(outputs.get(page, ""))
        for item in page_record.get("annotations", []):
            text = str(item.get("text") or "")
            gold = normalize_text(text)
            if not gold:
                continue
            strict = gold in output
            fuzzy = strict or _longest_contiguous_ratio(gold, output) >= 0.9
            dimensions = {
                "language": str(page_record.get("language") or "unknown"),
                "label": str(item.get("label") or "other"),
                "length": _length_bin(len(gold)),
            }
            for dimension, value in dimensions.items():
                groups[f"{dimension}:{value}"]["total"] += 1
                groups[f"{dimension}:{value}"]["strict"] += int(strict)
                groups[f"{dimension}:{value}"]["fuzzy_90"] += int(fuzzy)
            for feature in _features(text):
                groups[f"feature:{feature}"]["total"] += 1
                groups[f"feature:{feature}"]["strict"] += int(strict)
                groups[f"feature:{feature}"]["fuzzy_90"] += int(fuzzy)
            if not strict:
                misses.append(
                    {
                        "page": page,
                        "language": dimensions["language"],
                        "label": dimensions["label"],
                        "text": text,
                        "normalized_characters": len(gold),
                        "features": _features(text),
                        "fuzzy_90": fuzzy,
                        "longest_contiguous_ratio": _longest_contiguous_ratio(
                            gold, output
                        ),
                    }
                )
    summaries = []
    for key, count in sorted(groups.items()):
        total = count["total"]
        summaries.append(
            {
                "group": key,
                **count,
                "strict_recall": count["strict"] / total,
                "fuzzy_90_recall": count["fuzzy_90"] / total,
            }
        )
    return {
        "groups": summaries,
        "strict_misses": len(misses),
        "strict_misses_already_fuzzy_90": sum(item["fuzzy_90"] for item in misses),
        "misses": sorted(
            misses,
            key=lambda item: (
                item["longest_contiguous_ratio"],
                -item["normalized_characters"],
            ),
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = analyze(
        _read(args.case.resolve() / "manifest.json"),
        _read(args.run.resolve() / "document.json"),
    )
    report = {
        "schema_version": "xfund-scan-text-error-analysis-v1",
        "status": "COMPLETED_DEVELOPMENT_DIAGNOSTIC_ONLY",
        "created_at": datetime.now(UTC).isoformat(),
        "run": str(args.run.resolve()),
        "gold_used_for_diagnosis": True,
        "gold_used_for_routing": False,
        **result,
        "claim_boundary": (
            "This error analysis may prioritize research but cannot directly alter output, "
            "select candidates per item, tune a lexical replacement list, or score a holdout."
        ),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    worst = sorted(result["groups"], key=lambda item: item["strict_recall"])[:8]
    print(
        json.dumps(
            {
                "status": report["status"],
                "strict_misses": result["strict_misses"],
                "misses_fuzzy_90": result["strict_misses_already_fuzzy_90"],
                "worst_groups": worst,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
