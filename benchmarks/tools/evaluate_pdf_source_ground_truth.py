"""Evaluate a rich-text document against source-derived PDF evidence.

This complements (rather than replaces) OmniDocBench.  It measures page
coverage, Unicode/output integrity, source-text agreement and structural
proxies.  Formula CDM and table TEDS are reported as unavailable unless a
human-reviewed LaTeX/HTML truth exists.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def norm(value: str) -> str:
    value = value.replace("\u00ad", "")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def block_text(block: dict[str, Any]) -> str:
    # Prefer one canonical textual field.  Concatenating text+markdown+
    # natural_language would duplicate every page several times and distort
    # source agreement (and make long-page comparison unnecessarily quadratic).
    values = [block.get("text")]
    natural = block.get("natural_language")
    if not values[0] and isinstance(natural, dict):
        values.append(natural.get("text"))
    if not values[0]:
        values.append(block.get("latex"))
    table = block.get("table")
    if isinstance(table, dict):
        values.extend([table.get("markdown"), table.get("tsv")])
    image = block.get("image")
    if isinstance(image, dict):
        values.extend([image.get("alt"), image.get("caption")])
    return " ".join(str(value) for value in values if value)


def evaluate(ground_truth_path: Path, document_path: Path, output_path: Path) -> dict[str, Any]:
    ground_truth = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    document = json.loads(document_path.read_text(encoding="utf-8"))
    source = ground_truth["source"]
    blocks = [item for item in document.get("blocks") or [] if isinstance(item, dict)]
    by_page: dict[int, list[dict[str, Any]]] = {}
    for block in blocks:
        page = block.get("page")
        if isinstance(page, int):
            by_page.setdefault(page, []).append(block)
    source_path = Path(str(source["path"]))
    source_hash_matches = source_path.is_file() and sha256_file(source_path) == source["sha256"]
    pages = []
    weighted_similarity = 0.0
    total_chars = 0
    exact_pages = 0
    for item in ground_truth["pages"]:
        page_number = int(item["page"])
        expected = norm(str(item["text"].get("normalized") or ""))
        predicted = norm(" ".join(block_text(block) for block in by_page.get(page_number, [])))
        # Token-level LCS similarity is a bounded structural proxy; it is not
        # OmniDocBench's character Edit_dist and is labelled accordingly.
        expected_tokens = expected.split()
        predicted_tokens = predicted.split()
        similarity = (
            SequenceMatcher(None, expected_tokens, predicted_tokens, autojunk=False).ratio()
            if expected or predicted
            else 1.0
        )
        if expected and predicted:
            weighted_similarity += similarity * len(expected)
            total_chars += len(expected)
        if expected == predicted:
            exact_pages += 1
        pages.append({
            "page": page_number,
            "source_chars": len(expected),
            "predicted_chars": len(predicted),
            "predicted_blocks": len(by_page.get(page_number, [])),
            "source_text_present": bool(expected),
            "prediction_present": page_number in by_page,
            "token_sequence_similarity": similarity,
            "formula_source_candidates": len(item.get("formulas") or []),
            "image_source_objects": len(item.get("images") or []),
            "formula_predicted_blocks": sum(block.get("type") == "formula" for block in by_page.get(page_number, [])),
            "table_predicted_blocks": sum(block.get("type") == "table" for block in by_page.get(page_number, [])),
            "image_predicted_blocks": sum(block.get("type") in {"image", "figure", "picture"} for block in by_page.get(page_number, [])),
        })
    counts = Counter(str(block.get("type") or "unknown") for block in blocks)
    all_serialized = json.dumps(document, ensure_ascii=False)
    markdown_path = document_path.with_name("document.md")
    html_path = document_path.with_name("document.html")
    text_path = document_path.with_name("document.txt")
    output_files = {name: path.is_file() for name, path in {"json": document_path, "markdown": markdown_path, "html": html_path, "text": text_path}.items()}
    report = {
        "schema_version": "falconest-pdf-source-evaluation-v1",
        "status": "NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "quality_tier": "source_consistency_and_structural_proxy",
        "ground_truth": {
            "path": str(ground_truth_path.resolve()),
            "sha256": sha256_file(ground_truth_path),
            "status": ground_truth.get("status"),
            "semantic_gold": bool(ground_truth.get("benchmark", {}).get("semantic_gold")),
        },
        "prediction": {
            "path": str(document_path.resolve()),
            "recognition": document.get("recognition"),
            "source": document.get("source"),
        },
        "integrity": {
            "source_hash_matches": source_hash_matches,
            "source_page_count": source["page_count"],
            "predicted_page_count": document.get("source", {}).get("page_count"),
            "page_count_matches": document.get("source", {}).get("page_count") == source["page_count"],
            "pages_with_predictions": len(by_page),
            "page_coverage": len(by_page) / source["page_count"] if source["page_count"] else 0.0,
            "missing_pages": [page for page in range(1, source["page_count"] + 1) if page not in by_page],
            "output_files": output_files,
            "utf8_replacement_markers": all_serialized.count("\ufffd"),
            "undecodable_glyph_markers": document.get("transcription", {}).get(
                "undecodable_glyph_markers", 0
            ),
            "empty_blocks": sum(not block_text(block).strip() for block in blocks),
        },
        "metrics": {
            "weighted_source_text_sequence_similarity": weighted_similarity / total_chars if total_chars else None,
            "exact_normalized_source_pages": exact_pages,
            "exact_normalized_source_page_rate": exact_pages / len(ground_truth["pages"]) if ground_truth["pages"] else 0.0,
            "source_text_chars": total_chars,
            "predicted_block_count": len(blocks),
            "predicted_block_types": dict(counts),
            "source_formula_candidate_pages": sum(bool(item.get("formulas")) for item in ground_truth["pages"]),
            "source_formula_candidate_count": sum(len(item.get("formulas") or []) for item in ground_truth["pages"]),
            "predicted_formula_block_count": counts.get("formula", 0),
            "source_image_pages": sum(bool(item.get("images")) for item in ground_truth["pages"]),
            "source_embedded_image_count": sum(len(item.get("images") or []) for item in ground_truth["pages"]),
            "predicted_image_block_count": sum(counts.get(kind, 0) for kind in ("image", "figure", "picture")),
            "formula_cdm": {"status": "NOT_AVAILABLE", "reason": "No human-reviewed LaTeX truth for this book."},
            "table_teds": {"status": "NOT_AVAILABLE", "reason": "No human-reviewed HTML table truth for this book."},
            "reading_order": {"status": "PROXY_ONLY", "reason": "Source PDF does not expose semantic reading-order Gold."},
        },
        "page_diagnostics": pages,
        "claim_boundary": (
            "This report is not an OmniDocBench score. Text similarity compares parser output "
            "with the PDF's embedded text layer and can reward or penalize encoding/layout "
            "differences. Formula CDM, table TEDS and semantic image accuracy remain unscored "
            "until independent human Gold is completed."
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ground-truth", type=Path, required=True)
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.ground_truth.resolve(), args.document.resolve(), args.output.resolve())
    print(json.dumps({"status": result["status"], "integrity": result["integrity"], "metrics": result["metrics"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
