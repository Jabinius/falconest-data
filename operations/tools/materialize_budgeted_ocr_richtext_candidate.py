from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pipeline.export.unified import render_document_outputs
from pipeline.protocol import validate_document, validate_html


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--experiment", required=True, type=Path)
    parser.add_argument("--output-run", required=True, type=Path)
    args = parser.parse_args()
    source_run = args.source_run.resolve()
    output_run = args.output_run.resolve()
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite: {output_run}")
    output_run.mkdir(parents=True)
    document = _read(source_run / "document.json")
    run = _read(source_run / "run.json")
    candidate = _read(args.candidate.resolve())
    experiment = _read(args.experiment.resolve())
    additions: dict[int, dict[str, Any]] = {}
    for page in candidate["pages"]:
        appended = [str(line) for line in page.get("appended_lines", []) if str(line)]
        if not appended:
            continue
        page_number = int(page["page"])
        text = "\n".join(appended)
        additions[page_number] = {
            "id": f"budgeted-glm-supplement-p{page_number}",
            "type": "paragraph",
            "page": page_number,
            "reading_order": 0,
            "confidence": None,
            "confidence_source": "unavailable",
            "bbox": None,
            "provenance": {
                "framework": "glm-ocr",
                "framework_version": "ca5d8b3e287e",
                "mode": "budgeted-whole-page-text-supplement",
                "page": page_number,
                "fusion_policy": "append-line-dedup-0.98-without-primary-replacement",
                "gold_used": False,
            },
            "text": text,
            "markdown": text,
            "semantic_role": "budgeted_glm_text_supplement",
            "requires_review": True,
            "natural_language": {
                "text": text,
                "source": "model",
                "complete": False,
                "requires_review": True,
            },
        }
    merged = []
    inserted: set[int] = set()
    blocks = list(document["blocks"])
    for index, block in enumerate(blocks):
        merged.append(block)
        page = block.get("page")
        next_page = blocks[index + 1].get("page") if index + 1 < len(blocks) else None
        if isinstance(page, int) and page != next_page and page in additions:
            merged.append(additions[page])
            inserted.add(page)
    for page in sorted(set(additions) - inserted):
        merged.append(additions[page])
    for order, block in enumerate(merged):
        block["reading_order"] = order
    document["blocks"] = merged
    document["recognition"]["mode"] = (
        str(document["recognition"].get("mode") or "")
        + "+budgeted-glm-text-supplement"
    )
    document["budgeted_ocr_specialist"] = {
        "status": "EXPERIMENTAL_NOT_PROMOTED",
        "selected_pages": candidate["selected_pages"],
        "supplement_blocks": len(additions),
        "supplement_lines": sum(
            int(page["counts"]["appended_lines"])
            for page in candidate["pages"]
            if page.get("selected_for_glm")
        ),
        "gold_used": False,
        "requires_review": True,
        "output_ready_seconds": experiment.get("output_ready_seconds"),
        "claim_boundary": (
            "GLM lines are review-only coverage supplements. They do not replace Paddle "
            "blocks and may duplicate or reorder text."
        ),
    }
    validate_document(document)
    _write(output_run / "document.json", document)
    run["run_id"] = "budgeted-ocr-richtext-candidate-v1"
    run["status"] = "NEEDS_REVIEW"
    run["mode"] = document["recognition"]["mode"]
    _write(output_run / "run.json", run)
    render_document_outputs(document, output_run, source_run / "raw")
    html = (output_run / "document.html").read_text(
        encoding="utf-8", errors="strict"
    )
    validate_html(document, html)
    audit = {
        "schema_version": "budgeted-ocr-richtext-audit-v1",
        "status": "PASS_WITH_REVIEW_SUPPLEMENTS",
        "blocks": len(merged),
        "supplement_blocks": len(additions),
        "supplement_lines": document["budgeted_ocr_specialist"][
            "supplement_lines"
        ],
        "html_document_blocks": html.count('class="document-block"'),
        "html_copy_buttons": html.count('class="block-copy"'),
        "html_review_blocks": html.count('data-requires-review="true"'),
        "replacement_characters": html.count("\ufffd"),
        "all_blocks_have_copy_control": (
            html.count('class="document-block"')
            == html.count('class="block-copy"')
            == len(merged)
        ),
        "outputs": ["document.json", "document.md", "document.html", "document.txt"],
        "claim_boundary": (
            "Static HTML contract validation proves per-block controls and encoding, not "
            "clipboard behavior in every browser or semantic correctness."
        ),
    }
    _write(output_run / "richtext-audit.json", audit)
    print(json.dumps(audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
