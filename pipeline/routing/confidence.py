from __future__ import annotations

from collections import Counter
from typing import Any


ROUTING_POLICY_VERSION = "1.0"


def _alternatives(block: dict[str, Any]) -> list[dict[str, Any]]:
    value = block.get("candidate_alternatives")
    return [item for item in value or [] if isinstance(item, dict)]


def _has_structured_table(block: dict[str, Any]) -> bool:
    table = block.get("table")
    return isinstance(table, dict) and bool(table.get("cells"))


def _has_image_semantics(block: dict[str, Any]) -> bool:
    def meaningful(value: Any) -> bool:
        text = str(value or "").strip().lower()
        if not text:
            return False
        # Provider placeholders are not semantic descriptions.
        if text in {"image", "figure", "chart"}:
            return False
        if text.startswith(("image on page ", "figure on page ", "chart on page ")):
            return False
        return True

    image = block.get("image")
    if meaningful(block.get("description")):
        return True
    if not isinstance(image, dict):
        return False
    return meaningful(image.get("alt")) or meaningful(image.get("caption"))


def classify_block_route(block: dict[str, Any]) -> dict[str, Any]:
    """Classify a block without changing recognized semantic content.

    The policy intentionally has no learned confidence threshold. Thresholds
    remain unfrozen until independent Gold exists. Cross-parser agreement is
    evidence, not semantic truth and never authorizes candidate replacement.
    """
    block_type = str(block.get("type") or "unknown")
    alternatives = _alternatives(block)
    agreements = {
        str(item.get("agreement") or "") for item in alternatives
    }
    reasons: list[str] = []
    fusion = block.get("fusion")
    if (
        isinstance(fusion, dict)
        and fusion.get("selection_policy") == "consensus-safe-selected"
    ):
        return {
            "policy_version": ROUTING_POLICY_VERSION,
            "stage": "consensus-safe-selected",
            "selection_authority": "unscored-cross-parser-consensus",
            "requires_review": True,
            "semantic_candidate_replacement_allowed": True,
            "confidence_threshold_applied": False,
            "reasons": [
                "payload selected only after exact agreement from two distinct auxiliary sources",
                "selection remains unscored until independent Gold and holdout evaluation",
            ],
        }

    if block.get("candidate_only"):
        stage = "suppressed-evidence"
        authority = "evidence-only"
        reasons.append("unmatched auxiliary candidate")
    elif isinstance(block.get("formula_visual_fallback"), dict):
        stage = "source-facsimile"
        authority = "review-required"
        reasons.extend(
            [
                "formula transcription failed the exactness gate",
                "source crop preserves visual evidence only",
            ]
        )
    elif "conflict" in agreements:
        stage = "primary-preserved-conflict"
        authority = "review-required"
        reasons.append("aligned parsers disagree on semantic content")
    elif block_type == "formula" and (
        block.get("formula_repairs") or block.get("requires_review")
    ):
        stage = "formula-specialist-or-review"
        authority = "review-required"
        reasons.append("formula has structural repair or unresolved review flag")
    elif block_type == "image" and not _has_image_semantics(block):
        stage = "image-specialist-or-review"
        authority = "review-required"
        reasons.append("image semantic description is unavailable")
    elif block_type == "table" and not _has_structured_table(block):
        stage = "table-specialist-or-review"
        authority = "review-required"
        reasons.append("table topology is unavailable")
    elif alternatives and agreements <= {"exact", "near-consensus"}:
        stage = "primary-preserved-consensus"
        authority = "primary-only"
        reasons.append(
            "cross-parser agreement supports retention but is not Gold"
        )
    elif block.get("confidence") is None:
        stage = "primary-preserved-unscored"
        authority = "primary-only"
        reasons.append(
            "no calibrated confidence; threshold routing remains disabled"
        )
    else:
        stage = "primary-preserved"
        authority = "primary-only"
        reasons.append("primary content retained")

    requires_review = authority in {"review-required", "evidence-only"}
    return {
        "policy_version": ROUTING_POLICY_VERSION,
        "stage": stage,
        "selection_authority": authority,
        "requires_review": requires_review,
        "semantic_candidate_replacement_allowed": False,
        "confidence_threshold_applied": False,
        "reasons": reasons,
    }


def annotate_document_routes(document: dict[str, Any]) -> dict[str, Any]:
    blocks = document.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("Document blocks are missing")
    stages: Counter[str] = Counter()
    review_blocks = 0
    for block in blocks:
        if not isinstance(block, dict):
            raise TypeError("Document block must be an object")
        route = classify_block_route(block)
        block["routing"] = route
        stages[route["stage"]] += 1
        if route["requires_review"]:
            review_blocks += 1
            block["requires_review"] = True
            narration = block.get("natural_language")
            if isinstance(narration, dict):
                narration["requires_review"] = True

    selection_count = sum(
        1
        for block in blocks
        if isinstance(block.get("fusion"), dict)
        and block["fusion"].get("selection_policy") == "consensus-safe-selected"
    )
    document["routing"] = {
        "policy_version": ROUTING_POLICY_VERSION,
        "status": (
            "ANNOTATED_WITH_UNSCORED_CONSENSUS_SELECTIONS"
            if selection_count
            else "ANNOTATED_NO_SEMANTIC_REPLACEMENT"
        ),
        "gold_used": False,
        "confidence_thresholds_frozen": False,
        "semantic_candidate_replacements": selection_count,
        "block_count": len(blocks),
        "review_block_count": review_blocks,
        "stage_counts": dict(sorted(stages.items())),
        "claim_boundary": (
            "Routing annotations preserve primary content and expose review "
            "or specialist paths. Strict two-source consensus selections remain "
            "unscored candidates and do not authorize promotion before independent "
            "Gold and holdout."
        ),
    }
    return document
