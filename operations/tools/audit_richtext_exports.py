"""Audit local rich-text export contracts for one conversion run.

The report is structural and non-scoring. It verifies traceability and package
integrity across JSON, HTML, Markdown, plain text and DOCX without claiming
semantic or pixel-level equivalence to the source PDF.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zipfile import ZipFile
from xml.etree import ElementTree as ET


BLOCK_ID_RE = re.compile(r"(?:p\d+-b\d+|f\d+)")
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def _no_replacement(path: Path, *, binary: bool = False) -> bool:
    if binary:
        return b"\xef\xbf\xbd" not in path.read_bytes()
    return "\ufffd" not in path.read_text(encoding="utf-8", errors="strict")


def audit(run_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    document = _read_json(run_dir / "document.json")
    blocks = [block for block in document.get("blocks", []) if isinstance(block, dict)]
    table_blocks = [block for block in blocks if block.get("type") == "table"]
    table_spans = [
        span
        for block in table_blocks
        for span in ((block.get("table") or {}).get("spans") or [])
        if isinstance(span, dict)
    ]
    json_rowspan_origins = sum(
        int(span.get("row_span") or 1) > 1 for span in table_spans
    )
    json_colspan_origins = sum(
        int(span.get("column_span") or 1) > 1 for span in table_spans
    )
    json_span_tables = sum(
        any(
            isinstance(span, dict)
            and (
                int(span.get("row_span") or 1) > 1
                or int(span.get("column_span") or 1) > 1
            )
            for span in ((block.get("table") or {}).get("spans") or [])
        )
        for block in table_blocks
    )
    # DOCX emits one vertical continuation cell per covered row and keeps a
    # horizontal span on that continuation when the source span is 2-D.
    json_vmerge_continuations = sum(
        max(0, int(span.get("row_span") or 1) - 1) for span in table_spans
    )
    json_docx_gridspans = sum(
        1 + max(0, int(span.get("row_span") or 1) - 1)
        for span in table_spans
        if int(span.get("column_span") or 1) > 1
    )
    block_ids = [str(block.get("id") or "") for block in blocks]
    expected = set(block_ids)
    html = (run_dir / "document.html").read_text(encoding="utf-8", errors="strict")
    markdown = (run_dir / "document.md").read_text(encoding="utf-8", errors="strict")
    plain = (run_dir / "document.txt").read_text(encoding="utf-8", errors="strict")
    html_ids = set(re.findall(r'data-block-id="([^"]+)"', html))
    docx_ids: set[str] = set()
    docx_integrity = False
    docx_review_markers = 0
    docx_visual_fallback_markers = 0
    docx_media = 0
    docx_table_count = 0
    docx_vmerge_restart_count = 0
    docx_vmerge_continue_count = 0
    docx_gridspan_count = 0
    docx_path = run_dir / "document.docx"
    with ZipFile(docx_path) as archive:
        docx_integrity = archive.testzip() is None
        xml_bytes = archive.read("word/document.xml")
        xml = xml_bytes.decode("utf-8", errors="strict")
        root = ET.fromstring(xml_bytes)
        ns = {"w": W_NS}
        docx_table_count = len(root.findall(".//w:tbl", ns))
        docx_vmerge_restart_count = len(root.findall('.//w:vMerge[@val="restart"]', ns))
        docx_vmerge_continue_count = len(root.findall('.//w:vMerge[@val="continue"]', ns))
        docx_gridspan_count = len(root.findall(".//w:gridSpan", ns))
        docx_ids = set(BLOCK_ID_RE.findall(xml)) & expected
        docx_review_markers = xml.count("FALCONEST_REVIEW_REQUIRED")
        docx_visual_fallback_markers = xml.count("FALCONEST_IMAGE_VISUAL_FALLBACK")
        docx_media = sum(name.startswith("word/media/") for name in archive.namelist())

    checks = {
        "json_block_ids_unique": len(block_ids) == len(expected) and "" not in expected,
        "html_block_ids_exact": html_ids == expected,
        "docx_block_ids_exact": docx_ids == expected,
        "docx_zip_integrity": docx_integrity,
        "html_table_count_exact": html.count("<table") == len(table_blocks),
        "html_rowspan_count_exact": html.count("rowspan=") == json_rowspan_origins,
        "html_colspan_count_exact": html.count("colspan=") == json_colspan_origins,
        "docx_table_count_exact": docx_table_count == len(table_blocks),
        "docx_vmerge_restart_count_exact": docx_vmerge_restart_count == json_rowspan_origins,
        "docx_vmerge_continue_count_exact": docx_vmerge_continue_count == json_vmerge_continuations,
        "docx_gridspan_count_exact": docx_gridspan_count == json_docx_gridspans,
        "markdown_nonempty": bool(markdown.strip()),
        # Markdown pipe tables have no span syntax.  The exporter therefore
        # emits a valid inline HTML table for every table whose normalized
        # structure contains rowspan/colspan.
        "markdown_span_tables_preserved": (
            json_span_tables == 0
            or markdown.count("<table") >= json_span_tables
        ),
        "plain_text_nonempty": bool(plain.strip()),
        "all_outputs_no_replacement_characters": all(
            _no_replacement(run_dir / name)
            for name in ("document.json", "document.html", "document.md", "document.txt")
        ) and _no_replacement(docx_path, binary=True),
        "html_contains_segmented_copy_controls": html.count('class="block-copy"') >= len(blocks),
        "html_formula_fallback_traceable": all(
            str(block.get("id")) in html
            for block in blocks
            if block.get("type") == "formula" and block.get("formula_visual_fallback")
        ),
        "visual_fallback_exported_in_html_and_docx": (
            sum(
                bool(block.get("image_visual_fallback"))
                for block in blocks
                if block.get("type") == "image"
            )
            == 0
            or (
                html.count('class="image-visual-fallback"')
                == sum(
                    bool(block.get("image_visual_fallback"))
                    for block in blocks
                    if block.get("type") == "image"
                )
                and docx_visual_fallback_markers
                == sum(
                    bool(block.get("image_visual_fallback"))
                    for block in blocks
                    if block.get("type") == "image"
                )
            )
        ),
    }
    return {
        "schema_version": "falconest-richtext-export-audit-1.0",
        "status": "PASS_LOCAL_EXPORT_CONTRACTS" if all(checks.values()) else "EXPORT_CONTRACT_NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "run_dir": str(run_dir),
        "blocks": len(blocks),
        "formats": {
            "json": True,
            "html": True,
            "markdown": bool(markdown.strip()),
            "plain_text": bool(plain.strip()),
            "docx": docx_integrity,
        },
        "html_block_ids": len(html_ids),
        "docx_block_ids": len(docx_ids),
        "json_table_blocks": len(table_blocks),
        "json_table_span_entries": len(table_spans),
        "json_row_span_gt1": json_rowspan_origins,
        "json_column_span_gt1": json_colspan_origins,
        "json_tables_with_nontrivial_spans": json_span_tables,
        "json_expected_docx_vmerge_continuations": json_vmerge_continuations,
        "json_expected_docx_gridspans": json_docx_gridspans,
        "html_table_count": html.count("<table"),
        "html_rowspan_count": html.count("rowspan="),
        "html_colspan_count": html.count("colspan="),
        "markdown_html_table_count": markdown.count("<table"),
        "docx_table_count": docx_table_count,
        "docx_vmerge_restart_count": docx_vmerge_restart_count,
        "docx_vmerge_continue_count": docx_vmerge_continue_count,
        "docx_gridspan_count": docx_gridspan_count,
        "segmented_copy_controls": html.count('class="block-copy"'),
        "formula_blocks": sum(block.get("type") == "formula" for block in blocks),
        "formula_visual_fallback_blocks": sum(
            bool(block.get("formula_visual_fallback"))
            for block in blocks
            if block.get("type") == "formula"
        ),
        "docx_review_markers": docx_review_markers,
        "image_visual_fallback_blocks": sum(
            bool(block.get("image_visual_fallback"))
            for block in blocks
            if block.get("type") == "image"
        ),
        "html_visual_fallback_images": html.count('class="image-visual-fallback"'),
        "docx_visual_fallback_markers": docx_visual_fallback_markers,
        "docx_media_parts": docx_media,
        "checks": checks,
        "score_eligible": False,
        "claim_boundary": (
            "This audit proves only local export/package integrity, block traceability, "
            "segmented-copy controls and no replacement characters for this run. It does "
            "not prove PDF semantic accuracy, table/formula correctness, pixel equivalence, "
            "or cross-platform renderer parity."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.run_dir)
    args.output.resolve().write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS_LOCAL_EXPORT_CONTRACTS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
