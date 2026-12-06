from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _longest_contiguous_ratio,
    _read,
    normalize_text,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest = _read(args.case.resolve() / "manifest.json")
    candidate = _read(args.candidate.resolve())
    outputs = {
        int(page["page"]): normalize_text(str(page.get("merged_text") or ""))
        for page in candidate["pages"]
    }
    spans = strict = fuzzy = 0
    selected_spans = selected_strict = 0
    selected_pages = set(candidate["selected_pages"])
    for record in manifest["pages"]:
        page = int(record["page"])
        output = outputs.get(page, "")
        for item in record.get("annotations", []):
            gold = normalize_text(str(item.get("text") or ""))
            if not gold:
                continue
            exact = gold in output
            near = exact or _longest_contiguous_ratio(gold, output) >= 0.9
            spans += 1
            strict += int(exact)
            fuzzy += int(near)
            if page in selected_pages:
                selected_spans += 1
                selected_strict += int(exact)
    report = {
        "schema_version": "budgeted-ocr-specialist-evaluation-v1",
        "status": "COMPLETED_DEVELOPMENT_REPLAY_NOT_HOLDOUT",
        "created_at": datetime.now(UTC).isoformat(),
        "generation_gold_used": bool(candidate["policy"]["gold_used"]),
        "evaluation_gold_used": True,
        "spans": spans,
        "strict": strict,
        "fuzzy_90": fuzzy,
        "strict_recall": strict / spans,
        "fuzzy_90_recall": fuzzy / spans,
        "selected_pages": sorted(selected_pages),
        "selected_page_span_recall": selected_strict / selected_spans,
        "budget": candidate["budget"],
        "all_pages_present": set(outputs) == {
            int(record["page"]) for record in manifest["pages"]
        },
        "promoted": False,
        "holdout": False,
        "claim_boundary": candidate["claim_boundary"],
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
