"""Build a source-grounded, OmniDocBench-shaped draft for a local PDF.

This is deliberately *not* a semantic Gold generator.  The PDF text/object
layer is evidence, not a human transcription.  The output therefore carries a
claim boundary and a review queue so downstream reports cannot silently call
the result 100% ground truth.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = ROOT / "pipeline/data/input/local/linear-algebra-strang-5e.pdf"
DEFAULT_OUTPUT = ROOT / "benchmarks/gold-candidates/linear-algebra-strang-5e-source-ground-truth-v1.json"
DEFAULT_REVIEW_OUTPUT = ROOT / "benchmarks/gold-candidates/linear-algebra-strang-5e-review-queue-v1.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_text(value: str) -> str:
    value = value.replace("\u00ad", "")
    value = value.replace("\r", "\n")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def bbox(poly: list[float]) -> list[float]:
    return [min(poly[0::2]), min(poly[1::2]), max(poly[0::2]), max(poly[1::2])]


def line_candidates(page: Any) -> list[dict[str, Any]]:
    """Extract deterministic text lines for a layout proxy.

    pdfplumber is used only to obtain coordinates.  The line category and
    formula flag remain source-inferred and are explicitly marked as such.
    """
    try:
        words = page.extract_words(
            x_tolerance=2,
            y_tolerance=3,
            keep_blank_chars=False,
            use_text_flow=False,
        )
    except Exception:
        words = []
    grouped: list[dict[str, Any]] = []
    for word in words:
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        top = float(word.get("top") or 0)
        line = next((item for item in grouped if abs(item["top"] - top) <= 3), None)
        if line is None:
            line = {"top": top, "words": []}
            grouped.append(line)
        line["words"].append(word)
    result: list[dict[str, Any]] = []
    for order, line in enumerate(sorted(grouped, key=lambda item: item["top"])):
        words_on_line = sorted(line["words"], key=lambda item: float(item.get("x0") or 0))
        text = " ".join(str(item.get("text") or "") for item in words_on_line).strip()
        if not text:
            continue
        x0 = min(float(item.get("x0") or 0) for item in words_on_line)
        x1 = max(float(item.get("x1") or 0) for item in words_on_line)
        y0 = min(float(item.get("top") or 0) for item in words_on_line)
        y1 = max(float(item.get("bottom") or y0) for item in words_on_line)
        formula = bool(
            re.search(
                r"(?:=|\b(?:sin|cos|det|rank|span|lambda|alpha|beta|gamma)\b|[∑∫√∞≤≥±])",
                text,
                flags=re.IGNORECASE,
            )
        )
        result.append(
            {
                "category_type": "formula" if formula else "text",
                "poly": [x0, y0, x1, y0, x1, y1, x0, y1],
                "order": order,
                "text": text,
                "source": "pdf-text-object-line-inference",
            }
        )
    return result


def embedded_images(page: Any) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for index, item in enumerate(getattr(page, "images", []) or []):
        x0 = float(item.get("x0") or 0)
        x1 = float(item.get("x1") or 0)
        top = float(item.get("top") or 0)
        bottom = float(item.get("bottom") or 0)
        raw = item.get("stream")
        payload = b""
        try:
            payload = raw.get_data() if raw is not None else b""
        except Exception:
            payload = b""
        values.append(
            {
                "id": f"p{int(page.page_number)}-image-{index + 1}",
                "poly": [x0, top, x1, top, x1, bottom, x0, bottom],
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest() if payload else None,
                "source": "embedded-pdf-image-object",
            }
        )
    return values


def choose_review_pages(page_records: list[dict[str, Any]], limit: int) -> list[int]:
    """Deterministically stratify review pages by risk and book position."""
    if not page_records:
        return []
    ranked = sorted(
        page_records,
        key=lambda item: (
            bool(item["formulas"]),
            bool(item["images"]),
            len(item["text"]["raw"]),
        ),
        reverse=True,
    )
    selected: list[int] = []
    for item in ranked:
        page = int(item["page"])
        if page not in selected:
            selected.append(page)
        if len(selected) >= max(1, limit // 2):
            break
    positions = {1, len(page_records), max(1, len(page_records) // 2)}
    positions.update(round(1 + i * (len(page_records) - 1) / max(1, limit - 1)) for i in range(limit))
    for page in sorted(positions):
        if 1 <= page <= len(page_records) and page not in selected:
            selected.append(page)
        if len(selected) >= limit:
            break
    return sorted(selected[:limit])


def build(source: Path, output: Path, review_output: Path, review_limit: int) -> dict[str, Any]:
    try:
        import pdfplumber
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment diagnostic
        raise RuntimeError(f"PDF dependencies unavailable: {exc}") from exc

    source = source.resolve()
    source_hash = sha256_file(source)
    reader = PdfReader(str(source), strict=False)
    records: list[dict[str, Any]] = []
    category_counts: Counter[str] = Counter()
    image_count = 0
    formula_count = 0
    with pdfplumber.open(str(source)) as pdf:
        for page_number, (pdf_page, reader_page) in enumerate(zip(pdf.pages, reader.pages), 1):
            raw_text = str(reader_page.extract_text() or "")
            normalized = normalize_text(raw_text)
            width = float(pdf_page.width or 0)
            height = float(pdf_page.height or 0)
            lines = line_candidates(pdf_page)
            images = embedded_images(pdf_page)
            formulas = [item for item in lines if item["category_type"] == "formula"]
            for item in lines:
                category_counts[item["category_type"]] += 1
            image_count += len(images)
            formula_count += len(formulas)
            layout_dets = []
            for index, item in enumerate(lines):
                layout_dets.append({"anno_id": f"p{page_number}-line-{index + 1}", **item})
            for item in images:
                layout_dets.append({
                    "anno_id": item["id"],
                    "category_type": "figure",
                    "poly": item["poly"],
                    "order": len(layout_dets),
                    "source": item["source"],
                })
            records.append(
                {
                    "page": page_number,
                    "page_info": {
                        "image_path": f"source://{source.stem}/page_{page_number:04d}",
                        "page_no": page_number,
                        "width": width,
                        "height": height,
                        "page_attribute": ["source-derived", "needs-visual-review"],
                    },
                    "text": {
                        "raw": raw_text,
                        "normalized": normalized,
                        "sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
                        "char_count": len(normalized),
                        "source": "pypdf-text-layer",
                    },
                    "layout_dets": layout_dets,
                    "formulas": [
                        {"id": item["anno_id"], "text": item["text"], "poly": item["poly"], "source": item["source"]}
                        for item in layout_dets
                        if item.get("category_type") == "formula"
                    ],
                    "tables": [],
                    "images": images,
                    "source_evidence": {
                        "pdf_page_index": page_number,
                        "mediabox": [0.0, 0.0, width, height],
                        "embedded_image_count": len(images),
                    },
                }
            )

    review_pages = choose_review_pages(records, review_limit)
    review_items = []
    for page_number in review_pages:
        record = records[page_number - 1]
        review_items.append(
            {
                "id": f"page-{page_number:04d}",
                "page": page_number,
                "axes": [
                    "text_fidelity",
                    "formula_boundary_and_latex",
                    "table_structure_if_present",
                    "figure_coverage_and_visible_text",
                    "reading_order",
                ],
                "source_evidence": {
                    "text_sha256": record["text"]["sha256"],
                    "formula_candidate_count": len(record["formulas"]),
                    "embedded_image_count": len(record["images"]),
                    "image_path": record["page_info"]["image_path"],
                },
                "decision": "PENDING",
                "review_notes": "Render the source page and independently verify each axis. Do not copy a parser output into Gold.",
            }
        )
    result = {
        "schema_version": "falconest-pdf-source-ground-truth-v1",
        "status": "DRAFT_SOURCE_GROUNDED_NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "benchmark": {
            "style": "OmniDocBench-shaped page_info/layout_dets",
            "public_benchmark": False,
            "semantic_gold": False,
            "holdout": False,
        },
        "source": {
            "path": str(source),
            "file_name": source.name,
            "sha256": source_hash,
            "size_bytes": source.stat().st_size,
            "page_count": len(records),
        },
        "summary": {
            "pages": len(records),
            "pages_with_text": sum(bool(item["text"]["normalized"]) for item in records),
            "pages_with_images": sum(bool(item["images"]) for item in records),
            "embedded_images": image_count,
            "formula_line_candidates": formula_count,
            "layout_category_counts": dict(category_counts),
            "review_queue_pages": len(review_items),
        },
        "claim_boundary": (
            "Text and image records are deterministic PDF-object evidence. Formula, figure, "
            "layout and reading-order labels are source-inferred proxies, not human semantic "
            "Gold. Official OmniDocBench metrics must not be reported from this draft until "
            "the review queue is independently adjudicated."
        ),
        "pages": records,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    review_manifest = {
        "schema_version": "falconest-pdf-ground-truth-review-queue-v1",
        "status": "PENDING_INDEPENDENT_REVIEW",
        "source_ground_truth": str(output),
        "source_ground_truth_sha256": sha256_file(output),
        "source": result["source"],
        "review_policy": "At least two independent reviewers; disagreements remain NEEDS_ADJUDICATION.",
        "items": review_items,
    }
    review_output.parent.mkdir(parents=True, exist_ok=True)
    review_output.write_text(json.dumps(review_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--review-output", type=Path, default=DEFAULT_REVIEW_OUTPUT)
    parser.add_argument("--review-pages", type=int, default=30)
    args = parser.parse_args()
    result = build(args.source, args.output, args.review_output, args.review_pages)
    print(json.dumps({"status": result["status"], "source": result["source"], "summary": result["summary"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
