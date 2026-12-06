from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pipeline.util import read_json, sha256_file


WORD_RE = re.compile(r"\w+", re.UNICODE)


def _normalize_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _normalize_latex_literal(value: object) -> str:
    text = _normalize_text(value)
    text = re.sub(r"\\(?:left|right)\b", "", text)
    return re.sub(r"\s+", "", text)


def _normalize_latex(value: object) -> str:
    """Remove presentation-only LaTeX differences without changing mathematics."""
    text = _normalize_text(value)
    text = re.sub(
        r"\\left\s*\[\s*\\begin\{array\}\{[^{}]*\}",
        r"\\begin{bmatrix}",
        text,
    )
    text = re.sub(
        r"\\end\{array\}\s*\\right\s*\]",
        r"\\end{bmatrix}",
        text,
    )
    previous = None
    while text != previous:
        previous = text
        text = re.sub(
            r"\\(?:mathrm|mathsf|mathbf|mathit|operatorname)\s*\{([^{}]*)\}",
            r"\1",
            text,
        )
    text = re.sub(r"\\(?:left|right)\b", "", text)
    text = text.replace(r"\,", "").replace(r"\_", "_")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"([_^])\{([A-Za-z0-9+-])\}", r"\1\2", text)
    return text


def _levenshtein(left: list[str], right: list[str]) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_item in enumerate(left, 1):
        current = [left_index]
        for right_index, right_item in enumerate(right, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[right_index] + 1,
                    previous[right_index - 1] + (left_item != right_item),
                )
            )
        previous = current
    return previous[-1]


def character_error_rate(reference: str, hypothesis: str) -> float:
    return _levenshtein(list(reference), list(hypothesis)) / max(len(reference), 1)


def word_error_rate(reference: str, hypothesis: str) -> float:
    reference_words = WORD_RE.findall(reference)
    hypothesis_words = WORD_RE.findall(hypothesis)
    return _levenshtein(reference_words, hypothesis_words) / max(
        len(reference_words), 1
    )


def _gold_blocks(gold: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for page in gold.get("pages", []):
        if not isinstance(page, dict):
            continue
        page_number = int(page.get("page") or 1)
        for item in page.get("blocks", []):
            if isinstance(item, dict):
                blocks.append({**item, "page": page_number})
    return blocks


def _block_fact_text(block: dict[str, Any]) -> str:
    block_type = block.get("type")
    if block_type in {"heading", "paragraph", "list", "quote", "code"}:
        return _normalize_text(block.get("text"))
    if block_type == "formula":
        return _normalize_text(block.get("latex"))
    if block_type == "table":
        table = block.get("table")
        if isinstance(table, dict):
            return _normalize_text(table.get("tsv"))
    if block_type == "image":
        image = block.get("image")
        if isinstance(image, dict):
            return _normalize_text(
                block.get("description")
                or image.get("caption")
                or image.get("alt")
            )
    return ""


def _fact_transcription(blocks: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        value for value in (_block_fact_text(item) for item in blocks) if value
    )


def _items_by_type(
    blocks: list[dict[str, Any]], block_type: str
) -> list[dict[str, Any]]:
    return [item for item in blocks if item.get("type") == block_type]


def _formula_metrics(
    reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]]
) -> dict[str, Any]:
    literal_expected = [
        _normalize_latex_literal(item.get("latex"))
        for item in _items_by_type(reference, "formula")
    ]
    literal_actual = [
        _normalize_latex_literal(item.get("latex"))
        for item in _items_by_type(hypothesis, "formula")
    ]
    expected = [
        _normalize_latex(item.get("latex"))
        for item in _items_by_type(reference, "formula")
    ]
    actual = [
        _normalize_latex(item.get("latex"))
        for item in _items_by_type(hypothesis, "formula")
    ]
    aligned = min(len(expected), len(actual))
    exact = sum(expected[index] == actual[index] for index in range(aligned))
    literal_exact = sum(
        literal_expected[index] == literal_actual[index]
        for index in range(aligned)
    )
    denominator = max(len(expected), len(actual))
    inline_expected = [
        _normalize_latex(value)
        for item in reference
        for value in item.get("inline_formulas", [])
        if isinstance(value, str) and value.strip()
    ]
    inline_actual = [
        _normalize_latex(value)
        for item in hypothesis
        for value in item.get("inline_formulas", [])
        if isinstance(value, str) and value.strip()
    ]
    inline_aligned = min(len(inline_expected), len(inline_actual))
    inline_exact = sum(
        inline_expected[index] == inline_actual[index]
        for index in range(inline_aligned)
    )
    inline_denominator = max(len(inline_expected), len(inline_actual))
    expected_joined = "\n".join(expected)
    actual_joined = "\n".join(actual)
    edit_similarity = (
        max(
            0.0,
            1.0
            - character_error_rate(expected_joined, actual_joined),
        )
        if expected_joined or actual_joined
        else None
    )
    return {
        "expected": len(expected),
        "actual": len(actual),
        "aligned": aligned,
        "exact": exact,
        "exact_rate": exact / denominator if denominator else None,
        "literal_exact": literal_exact,
        "literal_exact_rate": (
            literal_exact / denominator if denominator else None
        ),
        "edit_similarity": edit_similarity,
        "count_error": len(actual) - len(expected),
        "inline_expected": len(inline_expected),
        "inline_actual": len(inline_actual),
        "inline_exact": inline_exact,
        "inline_exact_rate": (
            inline_exact / inline_denominator if inline_denominator else None
        ),
        "inline_count_error": len(inline_actual) - len(inline_expected),
    }


def _table_metrics(
    reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]]
) -> dict[str, Any]:
    expected_tables = _items_by_type(reference, "table")
    actual_tables = _items_by_type(hypothesis, "table")
    expected_cells: list[str] = []
    actual_cells: list[str] = []
    for table_block in expected_tables:
        table = table_block.get("table")
        if isinstance(table, dict):
            expected_cells.extend(
                _normalize_text(cell)
                for row in table.get("cells", [])
                if isinstance(row, list)
                for cell in row
            )
    for table_block in actual_tables:
        table = table_block.get("table")
        if isinstance(table, dict):
            actual_cells.extend(
                _normalize_text(cell)
                for row in table.get("cells", [])
                if isinstance(row, list)
                for cell in row
            )
    aligned = min(len(expected_cells), len(actual_cells))
    exact = sum(
        expected_cells[index] == actual_cells[index] for index in range(aligned)
    )
    denominator = max(len(expected_cells), len(actual_cells))
    return {
        "expected_tables": len(expected_tables),
        "actual_tables": len(actual_tables),
        "expected_cells": len(expected_cells),
        "actual_cells": len(actual_cells),
        "cell_exact_rate": exact / denominator if denominator else None,
    }


def _image_fact_metrics(
    reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]]
) -> dict[str, Any]:
    expected_images = _items_by_type(reference, "image")
    actual_images = _items_by_type(hypothesis, "image")
    actual_narrations = [
        _normalize_text(
            block.get("natural_language", {}).get("text")
            if isinstance(block.get("natural_language"), dict)
            else block.get("description")
        ).casefold()
        for block in actual_images
    ]
    candidates: list[tuple[int, int, int]] = []
    for expected_index, block in enumerate(expected_images):
        image = block.get("image")
        required = (
            [
                _normalize_text(item).casefold()
                for item in image.get("required_facts", [])
                if _normalize_text(item)
            ]
            if isinstance(image, dict)
            else []
        )
        for actual_index, narration in enumerate(actual_narrations):
            candidates.append(
                (
                    sum(item in narration for item in required),
                    expected_index,
                    actual_index,
                )
            )
    matches: dict[int, int] = {}
    used_actual: set[int] = set()
    for score, expected_index, actual_index in sorted(
        candidates, reverse=True
    ):
        if score <= 0:
            break
        if expected_index not in matches and actual_index not in used_actual:
            matches[expected_index] = actual_index
            used_actual.add(actual_index)
    remaining_actual = [
        index for index in range(len(actual_images)) if index not in used_actual
    ]
    for expected_index in range(len(expected_images)):
        if expected_index not in matches and remaining_actual:
            matches[expected_index] = remaining_actual.pop(0)
    required_total = 0
    required_hits = 0
    forbidden_total = 0
    forbidden_hits = 0
    for index, block in enumerate(expected_images):
        image = block.get("image")
        if not isinstance(image, dict):
            continue
        required = [
            _normalize_text(item)
            for item in image.get("required_facts", [])
            if _normalize_text(item)
        ]
        forbidden = [
            _normalize_text(item)
            for item in image.get("forbidden_facts", [])
            if _normalize_text(item)
        ]
        actual_index = matches.get(index)
        narration = (
            actual_narrations[actual_index]
            if actual_index is not None
            else ""
        )
        required_total += len(required)
        forbidden_total += len(forbidden)
        required_hits += sum(item.casefold() in narration for item in required)
        forbidden_hits += sum(item.casefold() in narration for item in forbidden)
    return {
        "expected_images": len(expected_images),
        "actual_images": len(actual_images),
        "aligned_images": len(matches),
        "required_facts": required_total,
        "required_fact_recall": (
            required_hits / required_total if required_total else None
        ),
        "forbidden_facts": forbidden_total,
        "forbidden_fact_hits": forbidden_hits,
    }


def evaluate_document_against_gold(
    document: dict[str, Any],
    gold: dict[str, Any],
    *,
    source: Path | None = None,
) -> dict[str, Any]:
    expected_hash = gold.get("source_sha256")
    actual_hash = document.get("source", {}).get("sha256")
    if expected_hash and expected_hash != actual_hash:
        raise ValueError(
            f"Gold source SHA-256 mismatch: expected={expected_hash}, actual={actual_hash}"
        )
    if source is not None and expected_hash and sha256_file(source) != expected_hash:
        raise ValueError("Gold source SHA-256 does not match the provided source file.")
    reference_blocks = _gold_blocks(gold)
    hypothesis_blocks = [
        item for item in document.get("blocks", []) if isinstance(item, dict)
    ]
    reference_text = _normalize_text(
        gold.get("transcription") or _fact_transcription(reference_blocks)
    )
    hypothesis_text = _normalize_text(_fact_transcription(hypothesis_blocks))
    expected_types = [str(item.get("type") or "") for item in reference_blocks]
    actual_types = [str(item.get("type") or "") for item in hypothesis_blocks]
    type_distance = _levenshtein(expected_types, actual_types)
    return {
        "schema_version": "1.0",
        "source_sha256": actual_hash,
        "text": {
            "reference_characters": len(reference_text),
            "hypothesis_characters": len(hypothesis_text),
            "cer": character_error_rate(reference_text, hypothesis_text),
            "wer": word_error_rate(reference_text, hypothesis_text),
        },
        "blocks": {
            "expected": len(reference_blocks),
            "actual": len(hypothesis_blocks),
            "type_sequence_error_rate": type_distance
            / max(len(expected_types), 1),
        },
        "formulas": _formula_metrics(reference_blocks, hypothesis_blocks),
        "tables": _table_metrics(reference_blocks, hypothesis_blocks),
        "images": _image_fact_metrics(reference_blocks, hypothesis_blocks),
    }


def evaluate_paths(document_path: Path, gold_path: Path) -> dict[str, Any]:
    document = read_json(document_path)
    gold = read_json(gold_path)
    if not isinstance(document, dict) or not isinstance(gold, dict):
        raise ValueError("Document and gold files must be JSON objects.")
    return evaluate_document_against_gold(document, gold)
