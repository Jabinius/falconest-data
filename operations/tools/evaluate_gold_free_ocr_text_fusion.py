from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _longest_contiguous_ratio,
    _read,
    normalize_text,
)


def score_profile(profile: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    outputs = {
        int(page["page"]): normalize_text(str(page.get("merged_text") or ""))
        for page in profile["pages"]
    }
    spans = strict = fuzzy = 0
    for record in manifest["pages"]:
        if record.get("kind") not in {None, "scan"}:
            continue
        output = outputs.get(int(record["page"]), "")
        for item in record.get("annotations", []):
            gold = normalize_text(str(item.get("text") or ""))
            if not gold:
                continue
            exact = gold in output
            near = exact or _longest_contiguous_ratio(gold, output) >= 0.9
            spans += 1
            strict += int(exact)
            fuzzy += int(near)
    return {
        "name": profile["name"],
        "similarity_threshold": profile["similarity_threshold"],
        "spans": spans,
        "strict": strict,
        "fuzzy_90": fuzzy,
        "strict_recall": strict / spans if spans else None,
        "fuzzy_90_recall": fuzzy / spans if spans else None,
        "supplement_totals": profile["totals"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest = _read(args.case.resolve() / "manifest.json")
    candidates = _read(args.candidates.resolve())
    profiles = [score_profile(item, manifest) for item in candidates["profiles"]]
    report = {
        "schema_version": "gold-free-ocr-text-fusion-evaluation-v1",
        "status": "COMPLETED_DEVELOPMENT_NOT_HOLDOUT",
        "created_at": datetime.now(UTC).isoformat(),
        "generation_gold_used": bool(candidates["policy"]["gold_used"]),
        "evaluation_gold_used": True,
        "profiles": profiles,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "Development scores compare frozen candidate profiles. Choosing one is a "
            "development decision; the chosen policy must be frozen before holdout use."
        ),
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], "profiles": profiles}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
