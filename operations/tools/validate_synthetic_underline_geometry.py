from __future__ import annotations

import argparse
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


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate that every synthetic underline has a source path below "
            "the matching text object. This validates source geometry only."
        )
    )
    parser.add_argument("challenge_root", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()

    challenge_root = args.challenge_root.resolve()
    manifest = read_json(challenge_root / "manifest.json")
    mixed = next(
        document
        for document in manifest["documents"]
        if document["id"] == "mixed-script-adversarial-13"
    )
    source = challenge_root / mixed["path"]
    layer = extract_pdf_object_layer(source)
    pages: list[dict[str, Any]] = []

    if layer.get("status") != "COMPLETED":
        report = {
            "schema_version": "1.0",
            "status": "FAILED_ENVIRONMENT",
            "claim_boundary": (
                "This report validates source underline geometry only. It is "
                "not a converter score and cannot convert a failed Gold fact "
                "to a pass."
            ),
            "challenge_root": str(challenge_root),
            "source": str(source.resolve()),
            "object_layer_status": layer.get("status"),
            "error": layer.get("error"),
            "expected_pages": int(mixed["page_count"]),
            "audited_pages": 0,
            "passed_pages": 0,
            "pages": [],
            "passed": False,
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        if args.report.exists():
            raise FileExistsError(f"refusing to overwrite {args.report}")
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "status": report["status"],
            "error": report["error"],
            "report": str(args.report.resolve()),
        }, ensure_ascii=False))
        return 1

    for page in layer.get("pages") or []:
        candidates = [
            item
            for item in page.get("text_objects") or []
            if item.get("text") == "underlined span"
        ]
        page_number = int(page["page"])
        if len(candidates) != 1:
            pages.append(
                {
                    "page": page_number,
                    "passed": False,
                    "error": f"expected one text object, found {len(candidates)}",
                }
            )
            continue

        text_object = candidates[0]
        left, bottom, right, _ = text_object["bbox"]
        matching_lines: list[dict[str, Any]] = []
        for line in page.get("horizontal_lines") or []:
            line_left, line_bottom, line_right, line_top = line
            line_y = (line_bottom + line_top) / 2
            overlap = min(right, line_right) - max(left, line_left)
            if overlap >= max(3.0, (right - left) * 0.5):
                matching_lines.append(
                    {
                        "bbox": line,
                        "line_y": line_y,
                        "text_bottom": bottom,
                        "delta_from_text_bottom": line_y - bottom,
                        "below_text_bottom": line_y <= bottom,
                    }
                )

        classified = "underline" in (text_object.get("styles") or [])
        below = any(line["below_text_bottom"] for line in matching_lines)
        pages.append(
            {
                "page": page_number,
                "text_bbox": text_object["bbox"],
                "matching_lines": matching_lines,
                "classified_as_underline": classified,
                "passed": classified and below,
            }
        )

    expected_pages = int(mixed["page_count"])
    passed_pages = sum(bool(page["passed"]) for page in pages)
    passed = len(pages) == expected_pages and passed_pages == expected_pages
    report = {
        "schema_version": "1.0",
        "status": "VALIDATED_SOURCE_GEOMETRY" if passed else "FAILED",
        "claim_boundary": (
            "This report validates source underline geometry only. It is not "
            "a converter score and cannot convert a failed Gold fact to a pass."
        ),
        "challenge_root": str(challenge_root),
        "source": str(source.resolve()),
        "expected_pages": expected_pages,
        "audited_pages": len(pages),
        "passed_pages": passed_pages,
        "pages": pages,
        "passed": passed,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.report.exists():
        raise FileExistsError(f"refusing to overwrite {args.report}")
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "status": report["status"],
        "expected_pages": expected_pages,
        "audited_pages": len(pages),
        "passed_pages": passed_pages,
        "report": str(args.report.resolve()),
    }, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
