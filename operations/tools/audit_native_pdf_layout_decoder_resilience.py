"""Audit a real native-PDF run when optional image decoding is unavailable.

The native layout route must keep extracting text when pypdf cannot enumerate
an image object (for example, a JBIG2 stream without jbig2dec).  This audit
summarizes the completed run without turning the result into a semantic score.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[2]
        / "benchmarks"
        / "reports"
        / "native-pdf-layout-decoder-resilience-20260807.json",
    )
    args = parser.parse_args()
    run_root = args.run_root.resolve()
    output = args.output.resolve()
    pages_path = run_root / "raw" / "_falconest_native_pdf_layout_pages.json"
    run_path = run_root / "run.json"
    if not pages_path.is_file():
        raise FileNotFoundError(pages_path)
    pages_payload = read_json(pages_path)
    run_payload = read_json(run_path) if run_path.is_file() else {}
    pages = [
        item
        for item in pages_payload.get("native_pdf_layout_pages", [])
        if isinstance(item, dict)
    ]
    facsimile = pages_payload.get("facsimile") or {}
    image_errors = [
        {
            "page": int(page.get("page_index") or 0) + 1,
            "errors": list(page.get("image_extraction_errors") or []),
        }
        for page in pages
        if page.get("image_extraction_errors")
    ]
    native_text_pages = sum(bool(str(page.get("native_text") or "").strip()) for page in pages)
    image_blocks = sum(
        1
        for page in pages
        for block in page.get("parsing_res_list", []) or []
        if isinstance(block, dict) and block.get("block_label") == "image"
    )
    elapsed = float(run_payload.get("elapsed_seconds") or 0)
    page_count = len(pages)
    result: dict[str, Any] = {
        "schema_version": "falconest-native-pdf-layout-decoder-resilience-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "COMPLETED" if run_payload.get("status") == "COMPLETED" else str(run_payload.get("status") or "NOT_RUN"),
        "framework": "native-pdf-layout",
        "version": str(run_payload.get("version") or "1.0.0"),
        "mode": str(run_payload.get("mode") or "layout-safe"),
        "source": str(run_payload.get("source") or ""),
        "source_sha256": str(run_payload.get("source_sha256") or ""),
        "pages": page_count,
        "pages_with_text": native_text_pages,
        "page_errors": sum(bool(page.get("error")) for page in pages),
        "image_extraction_error_pages": len(image_errors),
        "image_extraction_error_count": sum(len(item["errors"]) for item in image_errors),
        "image_extraction_errors": image_errors,
        "image_blocks_written": image_blocks,
        "facsimile": {
            "renderer": facsimile.get("renderer"),
            "status": facsimile.get("status"),
            "pages": len(facsimile.get("pages") or []),
            "dpi": facsimile.get("dpi"),
            "fallback_from": facsimile.get("fallback_from"),
        },
        "elapsed_seconds": elapsed,
        "seconds_per_100_pages": round(elapsed / page_count * 100, 3) if page_count else None,
        "score_eligible": False,
        "claim_boundary": (
            "Real standard-print PDF decoder-resilience evidence only. The text pass "
            "completed while optional image enumeration failed on some pages and the "
            "facsimile renderer completed; this does not prove image semantics, formula "
            "accuracy, cross-platform parity, or universal 100% conversion."
        ),
        "run_report": relative(run_path, output.parents[2]) if run_path.is_file() else None,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "COMPLETED" and page_count else 2


if __name__ == "__main__":
    raise SystemExit(main())
