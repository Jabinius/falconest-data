"""Audit semantic output on the raster-wrapped public sample gap.

The gap pages are deliberately wrapped from public page images into single-page
PDFs.  That makes them useful for a raster/OCR probe, but it can also expose a
tool's image-only fallback.  This audit records that fact explicitly so an
image-only result is not mistaken for a native-PDF capability score.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--predictions-root", type=Path, required=True)
    parser.add_argument("--official-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    root = args.predictions_root.resolve()
    official = json.loads(args.official_report.read_text(encoding="utf-8-sig"))
    markdown = sorted(root.glob("*.md"))
    structured = sorted(
        path
        for path in root.glob("*.json")
        if path.name != "ground-truth-gap-23.json"
    )

    image_only_markdown = 0
    semantic_markdown = 0
    replacement_markdown = 0
    for path in markdown:
        text = path.read_text(encoding="utf-8-sig")
        if "\ufffd" in text or "�" in text:
            replacement_markdown += 1
        without_images = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
        if text.strip() and not without_images.strip():
            image_only_markdown += 1
        if without_images.strip():
            semantic_markdown += 1

    image_only_structured = 0
    structured_with_text_or_formula = 0
    for path in structured:
        value: Any = json.loads(path.read_text(encoding="utf-8-sig"))
        kids = value.get("kids") if isinstance(value, dict) else None
        kids = kids if isinstance(kids, list) else []
        types = {
            str(item.get("type") or "").lower()
            for item in kids
            if isinstance(item, dict)
        }
        if types and types <= {"image"}:
            image_only_structured += 1
        if types & {"text", "formula", "table", "paragraph", "title"}:
            structured_with_text_or_formula += 1

    expected = int((official.get("benchmark") or {}).get("page_count") or 0)
    report = {
        "schema_version": "falconest-public-sample-gap-output-audit-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "input_modality": "raster_wrapped_single_page_pdf",
        "predictions_root": str(root),
        "official_report": str(args.official_report.resolve()),
        "expected_pages": expected,
        "markdown_pages": len(markdown),
        "structured_json_pages": len(structured),
        "markdown_image_only_pages": image_only_markdown,
        "markdown_semantic_nonempty_pages": semantic_markdown,
        "structured_image_only_pages": image_only_structured,
        "structured_text_or_formula_pages": structured_with_text_or_formula,
        "markdown_replacement_character_pages": replacement_markdown,
        "all_pages_image_only": (
            expected > 0
            and len(markdown) == expected
            and len(structured) == expected
            and image_only_markdown == expected
            and image_only_structured == expected
            and semantic_markdown == 0
        ),
        "score_eligible": False,
        "claim_boundary": (
            "This is a modality diagnostic for raster-wrapped page PDFs. It does "
            "not measure native-PDF extraction or universal conversion accuracy."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
