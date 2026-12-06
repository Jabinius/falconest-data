"""Probe deterministic nearby-image caption candidates without modifying a document."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.fusion.image_caption_candidates import build_nearby_caption_bundle
from pipeline.util import sha256_file


def _read_document(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError("document.json must contain an object")
    return value


def build_report(source: Path) -> dict[str, Any]:
    document = _read_document(source)
    bundle = build_nearby_caption_bundle(document)
    blocks = document.get("blocks")
    block_list = blocks if isinstance(blocks, list) else []
    images = [item for item in block_list if isinstance(item, dict) and item.get("type") == "image"]
    return {
        "schema_version": "falconest-nearby-image-caption-probe-1.0",
        "status": "NON_SCORING_CANDIDATE_PROBE",
        "created_at": datetime.now(UTC).isoformat(),
        "source_document": str(source),
        "source_document_sha256": sha256_file(source),
        "source_pages": document.get("source", {}).get("page_count"),
        "source_blocks": len(block_list),
        "image_blocks": len(images),
        "eligible_caption_blocks": bundle["eligible_caption_blocks"],
        "matched_items": bundle["matched_items"],
        "ambiguous_caption_blocks": bundle["ambiguous_caption_blocks"],
        "candidate_items": bundle["items"],
        "ambiguous": bundle["ambiguous"],
        "automatic_selection_performed": False,
        "primary_semantics_changed": False,
        "copy_boundary_preserved": True,
        "score_eligible": False,
        "claim_boundary": bundle["claim_boundary"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_document", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = build_report(args.source_document.resolve())
    args.output.resolve().write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
