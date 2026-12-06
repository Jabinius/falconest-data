from __future__ import annotations

import copy
from collections import Counter
from html.parser import HTMLParser
from typing import Any

from pipeline.protocol import validate_document


class HumanGoldWritebackError(ValueError):
    """Raised when an authority or writeback binding is incomplete or unsafe."""


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[dict[str, Any]]] = []
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag == "table":
            self._depth += 1
            if self._depth > 1:
                raise HumanGoldWritebackError("Nested tables are not supported by the writeback gate")
        if self._depth != 1:
            return
        if tag == "tr":
            if self._row is not None:
                raise HumanGoldWritebackError("Overlapping table rows")
            self._row = []
        elif tag in {"td", "th"}:
            if self._row is None or self._cell is not None:
                raise HumanGoldWritebackError("Table cell is outside a row or overlaps another cell")
            attributes = {name.casefold(): value for name, value in attrs}
            try:
                row_span = int(attributes.get("rowspan") or 1)
                column_span = int(attributes.get("colspan") or 1)
            except ValueError as error:
                raise HumanGoldWritebackError("Invalid table span") from error
            if row_span < 1 or column_span < 1:
                raise HumanGoldWritebackError("Invalid table span")
            self._cell = {
                "parts": [],
                "row_span": row_span,
                "column_span": column_span,
                "header": tag == "th",
            }
        elif tag == "br" and self._cell is not None:
            self._cell["parts"].append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if self._depth == 1 and tag in {"td", "th"}:
            if self._cell is None or self._row is None:
                raise HumanGoldWritebackError("Unbalanced table cell")
            text = " ".join("".join(self._cell.pop("parts")).split())
            self._row.append({**self._cell, "text": text})
            self._cell = None
        elif self._depth == 1 and tag == "tr":
            if self._row is None or self._cell is not None:
                raise HumanGoldWritebackError("Unbalanced table row")
            if self._row:
                self.rows.append(self._row)
            self._row = None
        if tag == "table":
            self._depth -= 1
            if self._depth < 0:
                raise HumanGoldWritebackError("Unbalanced table element")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["parts"].append(data)

    def close(self) -> None:
        super().close()
        if self._depth or self._row is not None or self._cell is not None:
            raise HumanGoldWritebackError("Unbalanced table HTML")
        if not self.rows:
            raise HumanGoldWritebackError("Human Gold table contains no rows")


def _table_payload(value: Any) -> dict[str, Any]:
    source_html = str(value or "").strip()
    if not source_html:
        raise HumanGoldWritebackError("Human Gold table is empty")
    parser = _TableParser()
    parser.feed(source_html)
    parser.close()
    occupied: set[tuple[int, int]] = set()
    anchors: dict[tuple[int, int], str] = {}
    spans: list[dict[str, Any]] = []
    max_row = len(parser.rows)
    max_column = 0
    for row_index, row in enumerate(parser.rows):
        column = 0
        for cell in row:
            while (row_index, column) in occupied:
                column += 1
            row_span = int(cell["row_span"])
            column_span = int(cell["column_span"])
            text = str(cell["text"])
            anchors[(row_index, column)] = text
            for target_row in range(row_index, row_index + row_span):
                for target_column in range(column, column + column_span):
                    if (target_row, target_column) in occupied:
                        raise HumanGoldWritebackError("Human Gold table spans overlap")
                    occupied.add((target_row, target_column))
            if row_span > 1 or column_span > 1:
                spans.append(
                    {
                        "row": row_index,
                        "column": column,
                        "row_span": row_span,
                        "column_span": column_span,
                        "text": text,
                    }
                )
            max_row = max(max_row, row_index + row_span)
            max_column = max(max_column, column + column_span)
            column += column_span
    if max_column < 1:
        raise HumanGoldWritebackError("Human Gold table contains no cells")
    cells = [
        [anchors.get((row, column), "") for column in range(max_column)]
        for row in range(max_row)
    ]
    escaped = [[cell.replace("|", r"\|") for cell in row] for row in cells]
    markdown_rows = ["| " + " | ".join(row) + " |" for row in escaped]
    markdown_rows.insert(1, "| " + " | ".join("---" for _ in range(max_column)) + " |")
    return {
        "cells": cells,
        "markdown": "\n".join(markdown_rows),
        "tsv": "\n".join("\t".join(row) for row in cells),
        "spans": spans,
        "human_verified_html": source_html,
    }


def _validate_authority(authority_id: str, authority: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    digest = str(authority.get("sha256") or "")
    gold = authority.get("document")
    if digest != expected.get("sha256"):
        raise HumanGoldWritebackError(f"Authority SHA-256 mismatch: {authority_id}")
    if not isinstance(gold, dict) or gold.get("schema_version") != expected.get("schema_version"):
        raise HumanGoldWritebackError(f"Authority schema mismatch: {authority_id}")
    counts = gold.get("counts") if isinstance(gold.get("counts"), dict) else {}
    items = gold.get("items")
    if (
        gold.get("status") != "VERIFIED"
        or gold.get("human_verified") is not True
        or gold.get("score_eligible") is not True
        or not isinstance(items, list)
        or not items
        or int(counts.get("verified") or 0) != len(items)
        or int(counts.get("expected") or 0) != len(items)
        or int(counts.get("unresolved") or 0) != 0
    ):
        raise HumanGoldWritebackError(f"Authority is not complete verified Gold: {authority_id}")
    return gold


def _item_index(gold: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in gold["items"]:
        if not isinstance(item, dict):
            raise HumanGoldWritebackError("Gold item must be an object")
        item_id = str(item.get("id") or item.get("job_id") or "")
        if not item_id or item_id in result:
            raise HumanGoldWritebackError("Gold item IDs must be non-empty and unique")
        result[item_id] = item
    return result


def _mark(block: dict[str, Any], *, authority_id: str, authority_sha256: str, item_id: str, axis: str) -> None:
    block["provenance"] = {
        **dict(block.get("provenance") or {}),
        "human_gold_writeback": {
            "authority_id": authority_id,
            "authority_sha256": authority_sha256,
            "item_id": item_id,
            "axis": axis,
            "human_verified": True,
            "holdout": False,
        },
    }


def _apply_image(block: dict[str, Any], gold: Any, *, authority_id: str, digest: str, item_id: str) -> None:
    if block.get("type") != "image" or not isinstance(gold, dict):
        raise HumanGoldWritebackError(f"Image Gold target/type mismatch: {item_id}")
    description = " ".join(str(gold.get("literal_description") or "").split())
    facts = [" ".join(str(value).split()) for value in gold.get("facts", []) if str(value).strip()]
    visible_text = " ".join(str(gold.get("visible_text") or "").split())
    if not description or not facts:
        raise HumanGoldWritebackError(f"Image Gold lacks description or facts: {item_id}")
    block["description"] = description
    block["image"]["alt"] = description
    narrative_parts = [description, "可见事实：" + "；".join(facts)]
    if visible_text:
        narrative_parts.append("图片内可见文字：" + visible_text)
        block.setdefault("field_candidates", {}).setdefault("image.visible_text", []).append(
            {
                "value": visible_text,
                "selected": True,
                "selection_reason": "complete-human-gold",
                "authority_id": authority_id,
                "authority_sha256": digest,
                "gold_used": True,
            }
        )
    block["natural_language"] = {
        "text": "。".join(narrative_parts).rstrip("。") + "。",
        "source": "derived",
        "complete": True,
        "requires_review": False,
    }
    _mark(block, authority_id=authority_id, authority_sha256=digest, item_id=item_id, axis="image_semantics")


def _apply_table(block: dict[str, Any], gold: Any, *, authority_id: str, digest: str, item_id: str) -> None:
    if block.get("type") != "table":
        raise HumanGoldWritebackError(f"Table Gold target/type mismatch: {item_id}")
    block["table"] = _table_payload(gold)
    block["natural_language"] = {
        "text": "人工核验表格，共 {} 行、{} 列。".format(
            len(block["table"]["cells"]), len(block["table"]["cells"][0])
        ),
        "source": "derived",
        "complete": False,
        "requires_review": True,
    }
    _mark(block, authority_id=authority_id, authority_sha256=digest, item_id=item_id, axis="table")


def _apply_formula(block: dict[str, Any], gold: Any, *, authority_id: str, digest: str, item_id: str) -> None:
    if block.get("type") != "formula":
        raise HumanGoldWritebackError(f"Formula Gold target/type mismatch: {item_id}")
    latex = str(gold or "").strip()
    if not latex:
        raise HumanGoldWritebackError(f"Formula Gold is empty: {item_id}")
    previous = str(block.get("latex") or "")
    if previous != latex:
        block["latex_source"] = previous
    block["latex"] = latex
    block.pop("formula_repairs", None)
    block["natural_language"] = {
        "text": f"公式（人工核验 LaTeX）：{latex}",
        "source": "derived",
        "complete": False,
        "requires_review": True,
    }
    _mark(block, authority_id=authority_id, authority_sha256=digest, item_id=item_id, axis="formula")


def _apply_reading_order(
    blocks: list[dict[str, Any]],
    gold: Any,
    mapping: Any,
    *,
    page: int,
) -> list[str]:
    if not isinstance(gold, list) or not gold or not isinstance(mapping, dict):
        raise HumanGoldWritebackError("Reading-order Gold and annotation mapping are required")
    annotations = [str(value) for value in gold]
    if set(mapping) != set(annotations) or len(annotations) != len(set(annotations)):
        raise HumanGoldWritebackError("Reading-order annotation mapping must exactly cover Gold")
    ordered_ids = [str(mapping[value]) for value in annotations]
    if len(ordered_ids) != len(set(ordered_ids)):
        raise HumanGoldWritebackError("Reading-order mapping contains duplicate block IDs")
    positions = []
    by_id = {str(block.get("id") or ""): block for block in blocks}
    for block_id in ordered_ids:
        block = by_id.get(block_id)
        if block is None or int(block.get("page") or 0) != page:
            raise HumanGoldWritebackError(f"Reading-order target is missing or on another page: {block_id}")
        positions.append(blocks.index(block))
    for position, block_id in zip(sorted(positions), ordered_ids, strict=True):
        blocks[position] = by_id[block_id]
    return ordered_ids


def apply_human_gold_writeback(
    document: dict[str, Any],
    *,
    document_sha256: str,
    plan: dict[str, Any],
    authorities: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Apply only complete, hash-bound Human Gold to the unified document."""
    validate_document(document)
    if plan.get("schema_version") != "falconest-human-gold-writeback-plan-1.0":
        raise HumanGoldWritebackError("Unsupported Human Gold writeback plan")
    if plan.get("source_sha256") != document.get("source", {}).get("sha256"):
        raise HumanGoldWritebackError("Writeback plan source SHA-256 mismatch")
    if plan.get("document_sha256") != document_sha256:
        raise HumanGoldWritebackError("Writeback plan document SHA-256 mismatch")
    expected_authorities = plan.get("authorities")
    if not isinstance(expected_authorities, dict) or not expected_authorities:
        raise HumanGoldWritebackError("Writeback plan has no authorities")
    authority_gold: dict[str, dict[str, Any]] = {}
    authority_items: dict[str, dict[str, dict[str, Any]]] = {}
    for authority_id, expected in expected_authorities.items():
        if not isinstance(expected, dict) or authority_id not in authorities:
            raise HumanGoldWritebackError(f"Missing writeback authority: {authority_id}")
        gold = _validate_authority(authority_id, authorities[authority_id], expected)
        authority_gold[authority_id] = gold
        authority_items[authority_id] = _item_index(gold)
    rows = plan.get("items")
    if not isinstance(rows, list) or not rows:
        raise HumanGoldWritebackError("Writeback plan has no items")
    identities = [(str(row.get("authority_id")), str(row.get("gold_item_id"))) for row in rows if isinstance(row, dict)]
    if len(identities) != len(rows) or len(set(identities)) != len(identities):
        raise HumanGoldWritebackError("Writeback plan items must be objects with unique authority/item identities")

    result = copy.deepcopy(document)
    blocks = result["blocks"]
    by_id = {str(block.get("id") or ""): block for block in blocks}
    applied: list[dict[str, Any]] = []
    target_counts: Counter[str] = Counter()
    for row in rows:
        authority_id = str(row["authority_id"])
        item_id = str(row["gold_item_id"])
        expected = expected_authorities.get(authority_id)
        item = authority_items.get(authority_id, {}).get(item_id)
        if item is None or not isinstance(expected, dict):
            raise HumanGoldWritebackError(f"Planned Gold item is missing: {authority_id}/{item_id}")
        schema = str(authority_gold[authority_id].get("schema_version") or "")
        axis = "formula" if schema == "falconest-formula-human-gold-1.0" else str(item.get("axis") or "")
        if axis != str(row.get("axis") or ""):
            raise HumanGoldWritebackError(f"Planned axis does not match Gold: {item_id}")
        digest = str(expected["sha256"])
        if axis == "reading_order":
            page = int(row.get("page") or 0)
            ordered_ids = _apply_reading_order(
                blocks,
                item.get("gold"),
                row.get("annotation_to_block_id"),
                page=page,
            )
            for block_id in ordered_ids:
                _mark(by_id[block_id], authority_id=authority_id, authority_sha256=digest, item_id=item_id, axis=axis)
            applied.append({"authority_id": authority_id, "gold_item_id": item_id, "axis": axis, "target_block_ids": ordered_ids})
            continue
        target_id = str(row.get("target_block_id") or "")
        target_counts[target_id] += 1
        block = by_id.get(target_id)
        if not target_id or block is None:
            raise HumanGoldWritebackError(f"Writeback target block is missing: {target_id}")
        if axis == "image_semantics":
            _apply_image(block, item.get("gold"), authority_id=authority_id, digest=digest, item_id=item_id)
        elif axis == "table":
            _apply_table(block, item.get("gold"), authority_id=authority_id, digest=digest, item_id=item_id)
        elif axis == "formula":
            _apply_formula(block, item.get("gold_latex"), authority_id=authority_id, digest=digest, item_id=item_id)
        else:
            raise HumanGoldWritebackError(f"Unsupported Human Gold axis: {axis}")
        applied.append({"authority_id": authority_id, "gold_item_id": item_id, "axis": axis, "target_block_ids": [target_id]})
    duplicates = [block_id for block_id, count in target_counts.items() if count > 1]
    if duplicates:
        raise HumanGoldWritebackError("Multiple Gold items target the same block: " + ", ".join(duplicates))
    for index, block in enumerate(blocks):
        block["reading_order"] = index
    result["human_gold_writeback"] = {
        "status": "APPLIED_DEVELOPMENT_GOLD_NOT_HOLDOUT",
        "plan_schema_version": plan["schema_version"],
        "source_sha256": plan["source_sha256"],
        "input_document_sha256": document_sha256,
        "authority_sha256": {key: str(value["sha256"]) for key, value in expected_authorities.items()},
        "applied_items": applied,
        "applied_count": len(applied),
        "axis_counts": dict(Counter(item["axis"] for item in applied)),
        "human_verified": True,
        "holdout": False,
        "universal_accuracy_proof": False,
        "claim_boundary": (
            "Only complete hash-bound Human Gold is written back. This is development-set authority, "
            "not holdout evidence or proof of universal PDF accuracy. Formula natural-language speech "
            "and table summaries remain review-required unless separately verified."
        ),
    }
    result["recognition"] = {
        **dict(result.get("recognition") or {}),
        "mode": str(result.get("recognition", {}).get("mode") or "") + "+human-gold-writeback",
    }
    validate_document(result)
    return result
