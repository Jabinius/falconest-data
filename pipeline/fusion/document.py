from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from typing import Any

from pipeline.protocol import OUTPUT_PROTOCOL_VERSION
from pipeline.normalize.formula_syntax import formula_renderability_risks
from pipeline.routing.confidence import annotate_document_routes
from pipeline.util import utc_now


TEXT_TYPES = {"heading", "paragraph", "list", "quote", "code"}
FUSION_SELECTION_MODES = {"primary-preserved", "consensus-safe"}


def _normalized_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\W+", "", value, flags=re.UNICODE).casefold()


def _normalized_latex(value: object) -> str:
    if not isinstance(value, str):
        return ""
    result = value.strip()
    for left, right in (("$$", "$$"), (r"\[", r"\]")):
        if result.startswith(left) and result.endswith(right):
            result = result[len(left) : -len(right)]
            break
    return re.sub(r"\s+", "", result)


def _table_value(block: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    table = block.get("table")
    cells = table.get("cells") if isinstance(table, dict) else None
    if not isinstance(cells, list):
        return ()
    return tuple(
        tuple(_normalized_text(cell) for cell in row)
        for row in cells
        if isinstance(row, list)
    )


def _image_description(block: dict[str, Any]) -> str:
    image = block.get("image")
    value = (
        block.get("description")
        or (image.get("caption") if isinstance(image, dict) else "")
        or (image.get("alt") if isinstance(image, dict) else "")
    )
    return str(value or "").strip()


def _block_value(block: dict[str, Any]) -> Any:
    block_type = block.get("type")
    if block_type == "formula":
        return _normalized_latex(block.get("latex"))
    if block_type == "table":
        return _table_value(block)
    if block_type == "image":
        return _normalized_text(_image_description(block))
    return _normalized_text(block.get("markdown") or block.get("text"))


def _value_for_audit(block: dict[str, Any]) -> Any:
    block_type = block.get("type")
    if block_type == "formula":
        return block.get("latex")
    if block_type == "table":
        table = block.get("table")
        return copy.deepcopy(table.get("cells")) if isinstance(table, dict) else []
    if block_type == "image":
        return {
            "description": block.get("description"),
            "image": copy.deepcopy(block.get("image")),
        }
    return block.get("markdown") or block.get("text")


def _candidate_key(block_type: object, value: object) -> Any:
    """Return a conservative comparison key for an auxiliary value.

    This key is deliberately stricter than a semantic similarity score.  It is
    used only by the opt-in consensus-safe mode, never by the default fusion
    path and never by benchmark Gold scoring.
    """
    if block_type == "formula":
        return _normalized_latex(value)
    if block_type == "table":
        if not isinstance(value, list):
            return ()
        return tuple(
            tuple(_normalized_text(cell) for cell in row)
            for row in value
            if isinstance(row, list)
        )
    if block_type == "image":
        if isinstance(value, dict):
            value = value.get("description") or value.get("alt") or ""
        return _normalized_text(value)
    return _normalized_text(value)


def _latex_payload(value: object) -> str:
    result = str(value or "").strip()
    for left, right in (("$$", "$$"), (r"\[", r"\]")):
        if result.startswith(left) and result.endswith(right):
            return result[len(left) : -len(right)].strip()
    return result


def _table_markdown(cells: list[Any]) -> str:
    rows = [row for row in cells if isinstance(row, list)]
    return "\n".join(
        "| " + " | ".join(str(cell or "") for cell in row) + " |"
        for row in rows
    )


def _math_marker_signature(value: object) -> tuple[int, ...]:
    text = str(value or "")
    return (
        text.count("$$"),
        text.count("$"),
        text.count(r"\("),
        text.count(r"\)"),
        text.count(r"\["),
        text.count(r"\]"),
        text.count(r"\begin{"),
        text.count(r"\end{"),
    )


def _nonspace_length(value: object) -> int:
    return len(re.sub(r"\s+", "", str(value or "")))


def _candidate_payload_safety_reason(
    block: dict[str, Any], value: object
) -> str | None:
    """Reject consensus candidates that are structurally lossy by construction."""
    block_type = str(block.get("type") or "")
    if block_type in TEXT_TYPES:
        primary_value = block.get("markdown") or block.get("text") or ""
        primary_markers = _math_marker_signature(primary_value)
        candidate_markers = _math_marker_signature(value)
        if any(primary_markers) and candidate_markers != primary_markers:
            return "candidate-drops-or-changes-inline-math-markers"
        primary_length = _nonspace_length(primary_value)
        candidate_length = _nonspace_length(value)
        if primary_length >= 24 and candidate_length < max(12, primary_length * 0.55):
            return "candidate-is-less-than-55-percent-of-primary-text"
        if "\ufffd" in str(value or "") or "⟦UNDECODABLE_GLYPH" in str(value or ""):
            return "candidate-contains-encoding-or-undecodable-glyph-marker"
        return None
    if block_type == "table":
        primary_table = block.get("table")
        primary_cells = (
            primary_table.get("cells")
            if isinstance(primary_table, dict)
            else None
        )
        if not isinstance(primary_cells, list) or not isinstance(value, list):
            return None
        primary_shape = [len(row) for row in primary_cells if isinstance(row, list)]
        candidate_shape = [len(row) for row in value if isinstance(row, list)]
        if primary_shape and candidate_shape and primary_shape != candidate_shape:
            return "candidate-changes-table-shape"
        primary_nonempty = sum(
            bool(str(cell or "").strip())
            for row in primary_cells
            if isinstance(row, list)
            for cell in row
        )
        candidate_nonempty = sum(
            bool(str(cell or "").strip())
            for row in value
            if isinstance(row, list)
            for cell in row
        )
        if primary_nonempty >= 4 and candidate_nonempty < primary_nonempty * 0.7:
            return "candidate-drops-more-than-30-percent-of-nonempty-table-cells"
    if block_type == "formula":
        risks = formula_renderability_risks(_latex_payload(value))
        if risks:
            return "candidate-formula-renderability-risk:" + ",".join(sorted(risks))
    return None


def _apply_consensus_value(block: dict[str, Any], value: object) -> None:
    """Apply only the semantic payload, preserving primary geometry/provenance."""
    block_type = block.get("type")
    if block_type == "formula":
        latex = _latex_payload(value)
        block["latex"] = latex
        block["markdown"] = f"\\[\n{latex}\n\\]"
        return
    if block_type == "table":
        if not isinstance(value, list):
            return
        table = block.setdefault("table", {})
        if not isinstance(table, dict):
            return
        cells = copy.deepcopy(value)
        table["cells"] = cells
        table["markdown"] = _table_markdown(cells)
        table["tsv"] = "\n".join(
            "\t".join(str(cell or "") for cell in row)
            for row in cells
            if isinstance(row, list)
        )
        return
    text = str(value or "")
    block["text"] = text
    block["markdown"] = text


def _select_strict_auxiliary_consensus(
    block: dict[str, Any],
    *,
    minimum_support: int = 2,
    minimum_match_score: float = 0.45,
) -> dict[str, Any] | None:
    """Select a value only when two distinct auxiliaries agree exactly.

    Image descriptions are intentionally excluded: two agreeing captions can
    still be jointly hallucinated.  The function returns an audit record and
    mutates the block only after a unique winning group is found.
    """
    block_type = str(block.get("type") or "")
    if block_type == "image":
        return None
    alternatives = block.get("candidate_alternatives")
    if not isinstance(alternatives, list):
        return None
    primary_key = _block_value(block)
    groups: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for alternative in alternatives:
        if not isinstance(alternative, dict):
            continue
        alternative_type = str(alternative.get("type") or "")
        if alternative_type != block_type and not (
            alternative_type in TEXT_TYPES and block_type in TEXT_TYPES
        ):
            continue
        try:
            match_score = float(alternative.get("match_score") or 0.0)
        except (TypeError, ValueError):
            continue
        if match_score < minimum_match_score:
            continue
        safety_reason = _candidate_payload_safety_reason(
            block, alternative.get("value")
        )
        if safety_reason:
            alternative["selection_rejected_reason"] = safety_reason
            continue
        key = _candidate_key(block_type, alternative.get("value"))
        if not key or key == primary_key:
            continue
        groups[key].append(alternative)
    ranked = sorted(
        groups.items(),
        key=lambda item: (
            -len({str(candidate.get("source_index")) for candidate in item[1]}),
            -len(item[1]),
            repr(item[0]),
        ),
    )
    if not ranked:
        return None
    key, candidates = ranked[0]
    support = {
        str(candidate.get("source_index"))
        for candidate in candidates
        if candidate.get("source_index") is not None
    }
    if len(support) < minimum_support:
        return None
    top_support = len(support)
    if len(ranked) > 1:
        second_support = len({
            str(candidate.get("source_index"))
            for candidate in ranked[1][1]
            if candidate.get("source_index") is not None
        })
        if second_support == top_support:
            return None
    representative = candidates[0]
    old_value = _value_for_audit(block)
    _apply_consensus_value(block, representative.get("value"))
    for candidate in alternatives:
        if candidate in candidates:
            candidate["consensus_support"] = True
            candidate["selected"] = False
    representative["selected"] = True
    representative["selection_reason"] = (
        "strict-two-distinct-auxiliary-consensus;gold-free-candidate"
    )
    block["fusion"] = {
        **(
            block.get("fusion")
            if isinstance(block.get("fusion"), dict)
            else {}
        ),
        "agreement": "strict-auxiliary-consensus",
        "selection_policy": "consensus-safe-selected",
        "selected_source_indices": sorted(support),
        "selected_value_key": repr(key),
    }
    return {
        "block_id": block.get("id"),
        "type": block_type,
        "old_value": old_value,
        "new_value": _value_for_audit(block),
        "support": len(support),
        "source_indices": sorted(support),
        "selection_reason": representative["selection_reason"],
    }


def _compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_type = left.get("type")
    right_type = right.get("type")
    if left_type == right_type:
        return True
    return left_type in TEXT_TYPES and right_type in TEXT_TYPES


def _bbox_iou(left: dict[str, Any], right: dict[str, Any]) -> float | None:
    left_box = left.get("bbox")
    right_box = right.get("bbox")
    if not (
        isinstance(left_box, list)
        and isinstance(right_box, list)
        and len(left_box) == len(right_box) == 4
    ):
        return None
    left_provenance = left.get("provenance")
    right_provenance = right.get("provenance")
    def coordinate_space(
        block: dict[str, Any],
        box: list[Any],
        provenance: dict[str, Any] | None,
    ) -> str | None:
        explicit = (
            provenance.get("bbox_coordinate_space")
            if isinstance(provenance, dict)
            else None
        )
        if isinstance(explicit, str) and explicit:
            return explicit
        framework = (
            str(provenance.get("framework") or "")
            if isinstance(provenance, dict)
            else ""
        )
        if (
            framework in {"mineru", "paddleocr-vl"}
            and all(0.0 <= float(value) <= 1000.0 for value in box)
        ):
            return "normalized-1000"
        return None

    left_space = coordinate_space(left, left_box, left_provenance)
    right_space = coordinate_space(right, right_box, right_provenance)
    if left_space != right_space:
        return None
    x1 = max(float(left_box[0]), float(right_box[0]))
    y1 = max(float(left_box[1]), float(right_box[1]))
    x2 = min(float(left_box[2]), float(right_box[2]))
    y2 = min(float(left_box[3]), float(right_box[3]))
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    left_area = max(0.0, float(left_box[2]) - float(left_box[0])) * max(
        0.0, float(left_box[3]) - float(left_box[1])
    )
    right_area = max(0.0, float(right_box[2]) - float(right_box[0])) * max(
        0.0, float(right_box[3]) - float(right_box[1])
    )
    union = left_area + right_area - intersection
    return intersection / union if union else 0.0


def _value_similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    left_value = _block_value(left)
    right_value = _block_value(right)
    if isinstance(left_value, tuple) and isinstance(right_value, tuple):
        if left_value == right_value and left_value:
            return 1.0
        left_flat = "\n".join("\t".join(row) for row in left_value)
        right_flat = "\n".join("\t".join(row) for row in right_value)
        if not left_flat and not right_flat:
            return 0.0
        shape_bonus = 0.15 if (
            len(left_value) == len(right_value)
            and [len(row) for row in left_value]
            == [len(row) for row in right_value]
        ) else 0.0
        return min(
            1.0,
            SequenceMatcher(None, left_flat, right_flat).ratio() * 0.85
            + shape_bonus,
        )
    left_text = str(left_value or "")
    right_text = str(right_value or "")
    if left_text == right_text and left_text:
        return 1.0
    if not left_text or not right_text:
        return 0.0
    return SequenceMatcher(None, left_text, right_text).ratio()


def _match_score(left: dict[str, Any], right: dict[str, Any]) -> float:
    if left.get("page") != right.get("page") or not _compatible(left, right):
        return -1.0
    value_score = _value_similarity(left, right)
    iou = _bbox_iou(left, right)
    if iou is not None:
        if (
            left.get("type") == right.get("type") == "image"
            and iou >= 0.5
        ):
            return max(iou, value_score)
        return value_score * 0.7 + iou * 0.3
    order_distance = abs(
        int(left.get("reading_order", 0))
        - int(right.get("reading_order", 0))
    )
    order_score = max(0.0, 1.0 - order_distance / 8.0)
    return value_score * 0.85 + order_score * 0.15


def _source_signature(document: dict[str, Any]) -> tuple[str, int]:
    source = document.get("source")
    if not isinstance(source, dict):
        raise ValueError("Document source metadata is missing")
    return str(source.get("sha256") or ""), int(source.get("page_count") or 0)


def _recognition_label(document: dict[str, Any]) -> dict[str, Any]:
    recognition = document.get("recognition")
    if not isinstance(recognition, dict):
        recognition = {}
    return {
        "framework": recognition.get("framework"),
        "version": recognition.get("version"),
        "mode": recognition.get("mode"),
    }


def _mark_review(block: dict[str, Any]) -> None:
    block["requires_review"] = True
    narration = block.get("natural_language")
    if isinstance(narration, dict):
        narration["requires_review"] = True


def fuse_documents(
    primary: dict[str, Any],
    auxiliaries: list[dict[str, Any]],
    *,
    run_id: str = "fusion",
    match_threshold: float = 0.45,
    consensus_threshold: float = 0.97,
    selection_mode: str = "primary-preserved",
) -> dict[str, Any]:
    """Fuse candidates without using Gold or silently replacing disagreements.

    ``primary-preserved`` is the historical, fully conservative default.
    ``consensus-safe`` is an explicit experimental mode that can replace only
    text/formula/table payloads backed by two distinct auxiliary sources that
    agree exactly; it never selects image semantics and remains unscored until
    independent Gold and holdout evaluation exist.
    """
    if selection_mode not in FUSION_SELECTION_MODES:
        raise ValueError(
            f"Unsupported fusion selection mode: {selection_mode!r}; "
            f"expected one of {sorted(FUSION_SELECTION_MODES)}"
        )
    documents = [primary, *auxiliaries]
    signatures = [_source_signature(document) for document in documents]
    if not signatures[0][0] or signatures[0][1] < 1:
        raise ValueError("Primary source signature is incomplete")
    if any(signature != signatures[0] for signature in signatures[1:]):
        raise ValueError("Cannot fuse documents from different source bytes/pages")

    blocks = copy.deepcopy(primary.get("blocks"))
    if not isinstance(blocks, list):
        raise ValueError("Primary blocks are missing")
    source_labels = [_recognition_label(document) for document in documents]
    conflict_count = 0
    consensus_count = 0
    candidate_only_count = 0
    matched_orders: dict[
        tuple[int, int], list[tuple[dict[str, Any], dict[str, Any]]]
    ] = defaultdict(list)

    for auxiliary_index, auxiliary in enumerate(auxiliaries, 1):
        auxiliary_blocks = auxiliary.get("blocks")
        if not isinstance(auxiliary_blocks, list):
            raise ValueError("Auxiliary blocks are missing")
        unmatched = set(range(len(auxiliary_blocks)))
        for primary_block in blocks:
            if primary_block.get("candidate_only"):
                continue
            candidates = [
                (
                    _match_score(primary_block, auxiliary_blocks[index]),
                    index,
                )
                for index in unmatched
            ]
            candidates = [
                candidate
                for candidate in candidates
                if candidate[0] >= match_threshold
            ]
            if not candidates:
                continue
            score, selected_index = max(candidates)
            unmatched.remove(selected_index)
            auxiliary_block = auxiliary_blocks[selected_index]
            similarity = _value_similarity(primary_block, auxiliary_block)
            exact = _block_value(primary_block) == _block_value(auxiliary_block)
            agreement = (
                "exact"
                if exact and bool(_block_value(primary_block))
                else "near-consensus"
                if similarity >= consensus_threshold
                else "conflict"
            )
            alternative = {
                "source": source_labels[auxiliary_index],
                "source_index": auxiliary_index,
                "block_id": auxiliary_block.get("id"),
                "type": auxiliary_block.get("type"),
                "bbox": copy.deepcopy(auxiliary_block.get("bbox")),
                "confidence": auxiliary_block.get("confidence"),
                "value": _value_for_audit(auxiliary_block),
                "match_score": round(score, 6),
                "value_similarity": round(similarity, 6),
                "agreement": agreement,
                "selected": False,
                "selection_reason": "primary-preserved-no-gold",
            }
            primary_block.setdefault("candidate_alternatives", []).append(
                alternative
            )
            primary_block["fusion"] = {
                "agreement": agreement,
                "selection_policy": "primary-preserved-no-gold",
            }
            image_iou = _bbox_iou(primary_block, auxiliary_block)
            if (
                primary_block.get("type") == auxiliary_block.get("type") == "image"
                and image_iou is not None
                and image_iou >= 0.8
            ):
                auxiliary_description = _image_description(auxiliary_block)
                normalized_description = _normalized_text(auxiliary_description)
                is_generic = normalized_description.startswith("imageonpage")
                if (
                    not _image_description(primary_block)
                    and len(auxiliary_description) >= 12
                    and not is_generic
                ):
                    primary_block.setdefault("field_candidates", {}).setdefault(
                        "image.alt", []
                    ).append({
                        "value": auxiliary_description,
                        "source": source_labels[auxiliary_index],
                        "source_block_id": auxiliary_block.get("id"),
                        "method": "spatially-aligned-review-candidate",
                        "bbox_iou": round(image_iou, 6),
                        "requires_review": True,
                        "selected": False,
                    })
                    alternative["candidate_fields"] = ["image.alt"]
                    alternative["field_selection_reason"] = (
                        "primary-field-missing-and-image-bbox-iou-at-least-0.8;"
                        " retained-for-review-only"
                    )
                    primary_block["fusion"]["selection_policy"] = (
                        "primary-preserved; missing image alt candidate retained "
                        "without semantic replacement"
                    )
                    _mark_review(primary_block)
            if agreement == "conflict":
                conflict_count += 1
                _mark_review(primary_block)
            else:
                consensus_count += 1
                if primary_block.get("confidence") is None:
                    primary_block["confidence"] = (
                        0.95 if agreement == "exact" else 0.85
                    )
                    primary_block["confidence_source"] = "derived"
            matched_orders[(auxiliary_index, int(primary_block["page"]))].append(
                (primary_block, auxiliary_block)
            )

        for selected_index in sorted(unmatched):
            auxiliary_block = copy.deepcopy(auxiliary_blocks[selected_index])
            original_id = str(auxiliary_block.get("id") or selected_index)
            candidate_prefix = f"candidate-{auxiliary_index}-"
            auxiliary_block["id"] = f"{candidate_prefix}{original_id}"[:160]
            image = auxiliary_block.get("image")
            if isinstance(image, dict) and image.get("asset_ref"):
                image["asset_ref"] = (
                    f"{candidate_prefix}{image['asset_ref']}"
                )[:200]
            auxiliary_block["candidate_only"] = True
            auxiliary_block["suppressed"] = True
            auxiliary_block["suppression_reason"] = (
                "unmatched-auxiliary-candidate"
            )
            auxiliary_block["selected"] = False
            _mark_review(auxiliary_block)
            blocks.append(auxiliary_block)
            candidate_only_count += 1

    safe_consensus_selections: list[dict[str, Any]] = []
    if selection_mode == "consensus-safe":
        for block in blocks:
            if not isinstance(block, dict) or block.get("candidate_only"):
                continue
            selection = _select_strict_auxiliary_consensus(block)
            if selection is not None:
                safe_consensus_selections.append(selection)

    reading_order_conflicts: list[dict[str, Any]] = []
    for (auxiliary_index, page), pairs in matched_orders.items():
        pairs.sort(key=lambda pair: int(pair[0]["reading_order"]))
        for left, right in zip(pairs, pairs[1:]):
            left_order = int(left[1]["reading_order"])
            right_order = int(right[1]["reading_order"])
            if left_order <= right_order:
                continue
            conflict = {
                "page": page,
                "primary_block_ids": [left[0]["id"], right[0]["id"]],
                "auxiliary_source": source_labels[auxiliary_index],
                "auxiliary_orders": [left_order, right_order],
            }
            reading_order_conflicts.append(conflict)
            _mark_review(left[0])
            _mark_review(right[0])

    blocks.sort(
        key=lambda block: (
            int(block.get("page") or 1),
            bool(block.get("candidate_only")),
            int(block.get("reading_order") or 0),
            str(block.get("id") or ""),
        )
    )
    for reading_order, block in enumerate(blocks):
        block["reading_order"] = reading_order

    elapsed_seconds = sum(
        float(document.get("recognition", {}).get("elapsed_seconds") or 0.0)
        for document in documents
        if isinstance(document.get("recognition"), dict)
    )
    selection_rejection_reasons = Counter(
        str(alternative.get("selection_rejected_reason"))
        for block in blocks
        if isinstance(block, dict)
        for alternative in block.get("candidate_alternatives", [])
        if isinstance(alternative, dict)
        and alternative.get("selection_rejected_reason")
    )
    requires_review = bool(
        conflict_count or candidate_only_count or reading_order_conflicts
    )
    result = {
        "schema_version": OUTPUT_PROTOCOL_VERSION,
        "run_id": run_id,
        "created_at": utc_now(),
        "source": copy.deepcopy(primary["source"]),
        "recognition": {
            "framework": "falconest-fusion",
            "version": "1.0",
            "mode": "primary-preserved-block-consensus",
            "elapsed_seconds": round(elapsed_seconds, 3),
            "offline": True,
        },
        "transcription": copy.deepcopy(
            primary.get(
                "transcription",
                {
                    "fact_layer": "blocks",
                    "natural_language_field": "blocks[].natural_language",
                    "policy": "derived narration never replaces extracted facts",
                },
            )
        ),
        "fusion": {
            "no_gold_decisions": True,
            "primary": source_labels[0],
            "auxiliaries": source_labels[1:],
            "policy": (
                "primary-preserved; disagreements retained and reviewed"
                if selection_mode == "primary-preserved"
                else "strict-two-auxiliary-consensus; image-semantics-never-auto-selected"
            ),
            "selection_mode": selection_mode,
            "match_threshold": match_threshold,
            "consensus_threshold": consensus_threshold,
            "consensus_count": consensus_count,
            "conflict_count": conflict_count,
            "candidate_only_count": candidate_only_count,
            "safe_consensus_count": len(safe_consensus_selections),
            "safe_consensus_selections": safe_consensus_selections,
            "selection_rejected_count": sum(selection_rejection_reasons.values()),
            "selection_rejection_reasons": dict(sorted(selection_rejection_reasons.items())),
            "reading_order_conflicts": reading_order_conflicts,
            "requires_review": requires_review,
        },
        "blocks": blocks,
    }
    rendering = primary.get("rendering")
    if isinstance(rendering, dict):
        result["rendering"] = {
            **copy.deepcopy(rendering),
            "preserved_by_fusion": True,
            "preservation_reason": (
                "primary facts were never replaced by auxiliary candidates"
            ),
        }
    return annotate_document_routes(result)
