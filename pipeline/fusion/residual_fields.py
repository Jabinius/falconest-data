from __future__ import annotations

import copy
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from pipeline.normalize.pdf_object_layer import (
    bbox_overlap,
    extract_pdf_object_layer,
)
from pipeline.routing.region_execution import _document_block_bbox_to_pdf


def _normalized(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", value.casefold())


def _paddle_ocr_by_block(report: dict[str, Any]) -> dict[str, str]:
    results: dict[str, str] = {}
    for item in report.get("results", []):
        if not isinstance(item, dict) or item.get("role") != "residual-image-semantics":
            continue
        block_id = str(item.get("block_id") or "")
        for task in item.get("tasks", []):
            if isinstance(task, dict) and task.get("prompt") == "OCR:":
                results[block_id] = str(task.get("content") or "").strip()
                break
    return results


def _florence_ocr_by_block(report: dict[str, Any] | None) -> dict[str, str]:
    results: dict[str, str] = {}
    if not isinstance(report, dict):
        return results
    for item in report.get("results", []):
        if not isinstance(item, dict):
            continue
        block_id = str(item.get("block_id") or "")
        for task in item.get("tasks", []):
            if not isinstance(task, dict) or task.get("task") != "<OCR>":
                continue
            parsed = task.get("parsed", {})
            if isinstance(parsed, dict):
                results[block_id] = str(parsed.get("<OCR>") or "").strip()
            break
    return results


def _tokens(value: str) -> Counter[str]:
    return Counter(re.findall(r"[a-z]+|\d+(?:\.\d+)?", value.casefold()))


def _token_f1(left: str, right: str) -> float:
    left_tokens, right_tokens = _tokens(left), _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = sum((left_tokens & right_tokens).values())
    precision = overlap / sum(left_tokens.values())
    recall = overlap / sum(right_tokens.values())
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _overlapping_text_duplicates(
    document: dict[str, Any],
    image_block: dict[str, Any],
    ocr: str,
    *,
    similarity_threshold: float,
    token_f1_threshold: float,
) -> list[str]:
    image_bbox = image_block.get("bbox")
    if not isinstance(image_bbox, list) or len(image_bbox) != 4:
        return []
    page = int(image_block.get("page") or 0)
    matches: list[str] = []
    for block in document.get("blocks", []):
        if (
            not isinstance(block, dict)
            or block is image_block
            or block.get("type") == "image"
            or block.get("suppressed")
            or int(block.get("page") or 0) != page
        ):
            continue
        candidate_bbox = block.get("bbox")
        if (
            not isinstance(candidate_bbox, list)
            or len(candidate_bbox) != 4
            or bbox_overlap(image_bbox, candidate_bbox) <= 0
        ):
            continue
        narration = block.get("natural_language")
        text = str(
            block.get("text")
            or block.get("markdown")
            or (narration.get("text") if isinstance(narration, dict) else "")
            or ""
        ).strip()
        normalized_ocr = _normalized(ocr)
        normalized_text = _normalized(text)
        similarity = (
            SequenceMatcher(None, normalized_ocr, normalized_text).ratio()
            if normalized_ocr and normalized_text
            else 0.0
        )
        if similarity >= similarity_threshold or _token_f1(ocr, text) >= token_f1_threshold:
            matches.append(str(block.get("id") or ""))
    return matches


def evaluate_source_grounded_image_text(
    document: dict[str, Any],
    source: Path,
    paddle_report: dict[str, Any],
    florence_report: dict[str, Any] | None = None,
    *,
    similarity_threshold: float = 0.9,
    token_f1_threshold: float = 0.85,
) -> dict[str, Any]:
    layer = extract_pdf_object_layer(source)
    pages = {
        int(page.get("page") or 0): page
        for page in layer.get("pages", [])
        if isinstance(page, dict)
    }
    paddle_by_block = _paddle_ocr_by_block(paddle_report)
    florence_by_block = _florence_ocr_by_block(florence_report)
    records: list[dict[str, Any]] = []
    for block in document.get("blocks", []):
        if not isinstance(block, dict) or block.get("type") != "image":
            continue
        block_id = str(block.get("id") or "")
        ocr = paddle_by_block.get(block_id, "")
        if not ocr:
            continue
        page_number = int(block.get("page") or 0)
        page = pages.get(page_number)
        if not page:
            continue
        page_width = float(page.get("width") or 0)
        page_height = float(page.get("height") or 0)
        bbox = _document_block_bbox_to_pdf(
            block,
            page_width=page_width,
            page_height=page_height,
            padding=2.0,
        )
        if bbox is None:
            continue
        objects = [
            item
            for item in page.get("text_objects", [])
            if isinstance(item, dict)
            and isinstance(item.get("bbox"), list)
            and not item.get("visibility_candidate")
            and bbox_overlap(bbox, item["bbox"]) > 0
            and str(item.get("text") or "").strip()
        ]
        objects.sort(
            key=lambda item: (
                -round((float(item["bbox"][1]) + float(item["bbox"][3])) / 2, 1),
                float(item["bbox"][0]),
            )
        )
        source_text = " ".join(
            " ".join(str(item.get("text") or "").split()) for item in objects
        ).strip()
        normalized_ocr = _normalized(ocr)
        normalized_source = _normalized(source_text)
        similarity = (
            SequenceMatcher(None, normalized_ocr, normalized_source).ratio()
            if normalized_ocr and normalized_source
            else 0.0
        )
        containment = bool(
            normalized_ocr
            and normalized_source
            and (
                normalized_ocr in normalized_source
                or normalized_source in normalized_ocr
            )
            and min(len(normalized_ocr), len(normalized_source)) >= 4
        )
        florence_ocr = florence_by_block.get(block_id, "")
        normalized_florence = _normalized(florence_ocr)
        cross_model_similarity = (
            SequenceMatcher(None, normalized_ocr, normalized_florence).ratio()
            if normalized_ocr and normalized_florence
            else 0.0
        )
        token_f1 = _token_f1(ocr, source_text)
        three_way_agreement = bool(
            token_f1 >= token_f1_threshold
            and cross_model_similarity >= similarity_threshold
        )
        source_agreement = bool(
            similarity >= similarity_threshold
            or containment
            or three_way_agreement
        )
        duplicate_blocks = _overlapping_text_duplicates(
            document,
            block,
            ocr,
            similarity_threshold=similarity_threshold,
            token_f1_threshold=token_f1_threshold,
        )
        accepted = bool(source_agreement and not duplicate_blocks)
        records.append(
            {
                "block_id": block_id,
                "page": page_number,
                "bbox_pdf": bbox,
                "ocr": ocr,
                "source_object_text": source_text,
                "source_object_count": len(objects),
                "normalized_similarity": similarity,
                "containment": containment,
                "florence_ocr": florence_ocr,
                "cross_model_similarity": cross_model_similarity,
                "source_token_f1": token_f1,
                "three_way_agreement": three_way_agreement,
                "source_agreement": source_agreement,
                "overlapping_text_duplicate": bool(duplicate_blocks),
                "duplicate_block_ids": duplicate_blocks,
                "accepted": accepted,
                "selection_policy": (
                    "source-pdf-visible-object-agreement"
                    if accepted
                    else "reject-overlapping-text-duplicate"
                    if duplicate_blocks
                    else "retain-candidate-without-selection"
                ),
                "gold_used": False,
            }
        )
    return {
        "schema_version": "falconest-source-grounded-image-text-1.0",
        "source_sha256": document.get("source", {}).get("sha256"),
        "threshold": similarity_threshold,
        "token_f1_threshold": token_f1_threshold,
        "records": records,
        "summary": {
            "image_ocr_candidates": len(records),
            "source_grounded_accepted": sum(bool(item["accepted"]) for item in records),
            "overlapping_text_duplicates": sum(
                bool(item["overlapping_text_duplicate"]) for item in records
            ),
            "retained_unselected": sum(not bool(item["accepted"]) for item in records),
            "gold_used": False,
        },
        "claim_boundary": (
            "Acceptance proves only that OCR agrees with visible source-PDF text objects in "
            "the same image region, either in order or through a three-way token/model gate, "
            "and is not duplicated by an overlapping extracted text block. "
            "It does not describe non-text visual semantics or chart data."
        ),
    }


def apply_source_grounded_image_text(
    document: dict[str, Any], evaluation: dict[str, Any]
) -> dict[str, Any]:
    result = copy.deepcopy(document)
    blocks = {
        str(block.get("id") or ""): block
        for block in result.get("blocks", [])
        if isinstance(block, dict)
    }
    selected = 0
    for record in evaluation.get("records", []):
        if not isinstance(record, dict) or not record.get("accepted"):
            continue
        block = blocks.get(str(record.get("block_id") or ""))
        if not block or block.get("type") != "image":
            continue
        value = str(record.get("ocr") or "").strip()
        if not value:
            continue
        block.setdefault("field_candidates", {}).setdefault("image.visible_text", []).append(
            {
                "value": value,
                "selected": True,
                "selection_reason": "source-pdf-visible-object-agreement",
                "paddle_ocr": record.get("ocr"),
                "source_object_text": record.get("source_object_text"),
                "normalized_similarity": record.get("normalized_similarity"),
                "gold_used": False,
            }
        )
        natural = block.get("natural_language")
        if isinstance(natural, dict):
            natural["text"] = f"图片内可见文字：{value}。图片的非文字视觉语义仍需复核。"
            natural["source"] = "derived"
            natural["complete"] = False
            natural["requires_review"] = True
        selected += 1
    result["source_grounded_image_text"] = {
        "status": "APPLIED",
        "selected_fields": selected,
        "candidate_fields": int(
            evaluation.get("summary", {}).get("image_ocr_candidates") or 0
        ),
        "gold_used": False,
        "non_text_semantics_selected": 0,
        "claim_boundary": evaluation.get("claim_boundary"),
    }
    return result
