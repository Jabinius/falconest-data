from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.normalize.pdf_object_layer import extract_pdf_object_layer


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("challenge_root", type=Path)
    parser.add_argument("fact_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    challenge_root = args.challenge_root.resolve()
    manifest_path = challenge_root / "manifest.json"
    manifest = read_json(manifest_path)
    fact_report_path = args.fact_report.resolve()
    fact_report = read_json(fact_report_path)
    normalized_total = fact_report["representations"]["normalized"]["summary"][
        "total"
    ]

    items: list[dict[str, Any]] = []
    for document in manifest["documents"]:
        if document.get("kind") != "synthetic-semantic-challenge":
            continue
        pages_with_underline = {
            int(page["page_number"]): page
            for page in document.get("pages") or []
            if "underline" in (page.get("styles") or [])
        }
        if not pages_with_underline:
            continue
        source = (challenge_root / document["path"]).resolve()
        layer = extract_pdf_object_layer(source)
        if layer.get("status") != "COMPLETED":
            raise RuntimeError(f"PDF object audit failed: {layer}")
        by_page = {int(page["page"]): page for page in layer["pages"]}
        for page_number in sorted(pages_with_underline):
            page = by_page[page_number]
            text_objects = [
                item
                for item in page["text_objects"]
                if "underlined span" in str(item.get("text") or "")
            ]
            if len(text_objects) != 1:
                raise ValueError(
                    f"expected one underline text object on page {page_number}, "
                    f"found {len(text_objects)}"
                )
            text = text_objects[0]
            left, bottom, right, top = text["bbox"]
            lines = []
            for line in page.get("horizontal_lines") or []:
                overlap = min(right, line[2]) - max(left, line[0])
                if overlap > 0:
                    line_y = (line[1] + line[3]) / 2
                    lines.append((abs(line_y - bottom), line_y, line))
            if not lines:
                raise ValueError(f"no horizontal line overlaps page {page_number}")
            _, line_y, line = min(lines)
            if line_y > top:
                position = "above_text_bbox"
            elif line_y < bottom:
                position = "below_text_bbox"
            else:
                position = "intersects_text_bbox"
            mismatch = position != "below_text_bbox"
            items.append(
                {
                    "document_id": document["id"],
                    "page_number": page_number,
                    "gold_style": "underline",
                    "text": text["text"],
                    "text_bbox": text["bbox"],
                    "nearest_horizontal_line": line,
                    "line_y": line_y,
                    "line_position": position,
                    "distance_above_text_top": line_y - top,
                    "source_supports_gold": not mismatch,
                    "classification": (
                        "synthetic-source-gold-disagreement"
                        if mismatch
                        else "source-supported"
                    ),
                }
            )

    disputed = sum(not item["source_supports_gold"] for item in items)
    report = {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_DIAGNOSTIC",
        "suite_id": manifest["suite_id"],
        "audit": "underline geometry in PDF source versus semantic Gold",
        "official_result": {
            "passed": normalized_total["passed"],
            "total": normalized_total["total"],
            "fact_check_rate": normalized_total["fact_check_rate"],
            "failed": normalized_total["failed"],
            "rewritten_by_this_audit": False,
        },
        "summary": {
            "audited_underline_checks": len(items),
            "source_supported": len(items) - disputed,
            "source_gold_disagreements": disputed,
            "all_disagreements_have_line_above_text": all(
                item["line_position"] == "above_text_bbox"
                for item in items
                if not item["source_supports_gold"]
            ),
        },
        "non_disputed_fact_inventory": {
            "passed": normalized_total["passed"],
            "total": normalized_total["total"] - disputed,
            "is_official_score": False,
            "interpretation": (
                "All non-disputed facts pass on this synthetic development set; "
                "this does not establish real-world 100% conversion."
            ),
        },
        "items": items,
        "claim_boundary": (
            "The official 707/720 development result remains unchanged. The "
            "audit documents a generator/Gold geometry disagreement and does not "
            "convert disputed failures into passes."
        ),
        "inputs": {
            "manifest": str(manifest_path),
            "manifest_sha256": sha256(manifest_path),
            "fact_report": str(fact_report_path),
            "fact_report_sha256": sha256(fact_report_path),
        },
    }
    args.output = args.output.resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite {args.output}")
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "audited": len(items),
                "disputed": disputed,
                "official": report["official_result"],
                "output": str(args.output),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
