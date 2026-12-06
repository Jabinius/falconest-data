from __future__ import annotations

import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from pypdf import PdfReader


TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
REPLACEMENT_RUN_RE = re.compile(r"\ufffd+")
RAW_UNDECODABLE_GLYPH_MARKER = "\x1a"
RAW_MARKER_RUN_RE = re.compile(
    rf"(?:{re.escape(RAW_UNDECODABLE_GLYPH_MARKER)})+"
)

# These characters are not an accuracy score. They are high-signal evidence that
# UTF-8 bytes were decoded as GBK/Latin-1 (or that a private-use OCR sentinel leaked
# into user text). A single ordinary euro sign is not enough; the validator requires
# either a private-use/sentinel character or at least two legacy mojibake hints.
MOJIBAKE_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff]")
MOJIBAKE_HINT_RE = re.compile(r"[ÃÂâðï鈼锟]")


def mojibake_marker_count(value: str) -> int:
    """Count high-signal encoding-corruption markers without rewriting text."""
    private_use = len(MOJIBAKE_PRIVATE_USE_RE.findall(value))
    hints = len(MOJIBAKE_HINT_RE.findall(value))
    if private_use:
        return private_use + hints
    return hints if hints >= 2 else 0


def _tokens(value: str) -> list[str]:
    return TOKEN_RE.findall(unicodedata.normalize("NFKC", value).casefold())


def token_recall(reference: str, candidate: str) -> float | None:
    reference_counts = Counter(_tokens(reference))
    if not reference_counts:
        return None
    candidate_counts = Counter(_tokens(candidate))
    overlap = sum(
        min(count, candidate_counts.get(token, 0))
        for token, count in reference_counts.items()
    )
    return overlap / sum(reference_counts.values())


def missing_native_lines(source_text: str, output_text: str) -> list[str]:
    """Return source lines that are poorly represented in the primary output."""

    output_counts = Counter(_tokens(output_text))
    missing: list[str] = []
    for raw_line in source_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        line_tokens = _tokens(line)
        if len(line_tokens) < 3 or len(line) < 12:
            continue
        line_counts = Counter(line_tokens)
        overlap = sum(
            min(count, output_counts.get(token, 0))
            for token, count in line_counts.items()
        )
        if overlap / sum(line_counts.values()) < 0.5:
            missing.append(line)
    return missing


def mark_undecodable_glyphs(value: str) -> tuple[str, int]:
    replacement_count = value.count("\ufffd")
    marker_count = value.count(RAW_UNDECODABLE_GLYPH_MARKER)
    rendered = REPLACEMENT_RUN_RE.sub(
            lambda match: f"⟦UNDECODABLE_GLYPH×{len(match.group(0))}⟧",
            value,
    )
    rendered = RAW_MARKER_RUN_RE.sub(
        lambda match: (
            "⟦UNDECODABLE_GLYPH×"
            f"{match.group(0).count(RAW_UNDECODABLE_GLYPH_MARKER)}⟧"
        ),
        rendered,
    )
    return rendered, replacement_count + marker_count


def sanitize_block_replacement_characters(blocks: list[dict[str, Any]]) -> int:
    """Replace undecodable glyph sentinels with explicit review markers.

    The recognizer's raw files remain untouched. Normalized rich-text fields must not
    silently expose U+FFFD, a question mark, or the raw substitute symbol as if it were
    source content.
    """

    total = 0
    for block in blocks:
        fields: list[dict[str, Any]] = []

        def visit(value: Any, path: str) -> Any:
            nonlocal total
            if isinstance(value, str):
                rendered, count = mark_undecodable_glyphs(value)
                if count:
                    total += count
                    fields.append({"path": path, "count": count})
                return rendered
            if isinstance(value, list):
                return [visit(item, f"{path}[{index}]") for index, item in enumerate(value)]
            if isinstance(value, dict):
                return {
                    key: visit(item, f"{path}.{key}" if path else str(key))
                    for key, item in value.items()
                }
            return value

        for key in list(block):
            if key == "undecodable_glyph_audit":
                continue
            block[key] = visit(block[key], str(key))
        if fields:
            block["undecodable_glyph_audit"] = {
                "count": sum(int(item["count"]) for item in fields),
                "fields": fields,
                "raw_recognizer_evidence_preserved": True,
                "automatic_character_inference_performed": False,
            }
            block["requires_review"] = True
            narration = block.get("natural_language")
            if isinstance(narration, dict):
                narration["complete"] = False
                narration["requires_review"] = True
    return total


def apply_native_text_coverage_supplements(
    source: Path,
    blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Append auditable native-text supplements on severely omitted pages.

    Supplements preserve the primary blocks and are always marked for review. They
    are a loss-prevention layer, not a silent semantic replacement or Gold route.
    """

    try:
        reader = PdfReader(str(source), strict=False)
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "pages_supplemented": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }
    output_by_page: dict[int, str] = {}
    for block in blocks:
        page = block.get("page")
        if not isinstance(page, int):
            continue
        value = str(block.get("text") or block.get("latex") or "")
        output_by_page[page] = "\n".join(
            part for part in (output_by_page.get(page, ""), value) if part
        )

    supplements: dict[int, dict[str, Any]] = {}
    for page_number, page in enumerate(reader.pages, 1):
        try:
            source_text = page.extract_text() or ""
        except Exception:
            continue
        output_text = output_by_page.get(page_number, "")
        source_tokens = _tokens(source_text)
        output_tokens = _tokens(output_text)
        recall = token_recall(source_text, output_text)
        if not (
            len(source_tokens) >= 20
            and recall is not None
            and recall < 0.5
            and len(output_tokens) < len(source_tokens) * 0.5
        ):
            continue
        lines = missing_native_lines(source_text, output_text)
        supplement_text = "\n".join(lines).strip()
        if not supplement_text:
            supplement_text = source_text.strip()
        supplement_text, undecodable_glyphs = mark_undecodable_glyphs(
            supplement_text
        )
        supplements[page_number] = {
            "id": f"p{page_number}-native-text-coverage-supplement",
            "type": "paragraph",
            "page": page_number,
            "reading_order": 0,
            "confidence": None,
            "confidence_source": "unavailable",
            "bbox": None,
            "text": supplement_text,
            "markdown": supplement_text,
            "semantic_role": "native_text_coverage_supplement",
            "requires_review": True,
            "coverage_supplement": {
                "source_tokens": len(source_tokens),
                "primary_output_tokens": len(output_tokens),
                "primary_native_token_recall": recall,
                "supplement_lines": len(lines),
                "undecodable_glyphs": undecodable_glyphs,
                "gold_used": False,
                "primary_content_replaced": False,
            },
            "provenance": {
                "framework": "pypdf",
                "framework_version": "native-text-anchor",
                "mode": "severe-omission-supplement",
                "page": page_number,
                "raw_type": "native_text_coverage_supplement",
            },
        }

    if supplements:
        merged: list[dict[str, Any]] = []
        inserted: set[int] = set()
        for index, block in enumerate(blocks):
            merged.append(block)
            page = block.get("page")
            next_page = blocks[index + 1].get("page") if index + 1 < len(blocks) else None
            if isinstance(page, int) and page != next_page and page in supplements:
                merged.append(supplements[page])
                inserted.add(page)
        for page in sorted(set(supplements) - inserted):
            merged.append(supplements[page])
        blocks[:] = merged
        for reading_order, block in enumerate(blocks):
            block["reading_order"] = reading_order

    return {
        "status": "COMPLETED",
        "pages_supplemented": len(supplements),
        "pages": sorted(supplements),
        "gold_used": False,
        "primary_content_replaced": False,
        "claim_boundary": (
            "Supplements reduce born-digital text omission but may duplicate content or "
            "have imperfect reading order; every supplement requires review."
        ),
    }
