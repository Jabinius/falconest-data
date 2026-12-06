"""Attach local image-model outputs as auditable, non-authoritative fields."""

from __future__ import annotations

from collections import Counter
from typing import Any


def _text_value(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = [_text_value(item) for item in value.values()]
        return "\n".join(item for item in parts if item).strip()
    if isinstance(value, list):
        parts = [_text_value(item) for item in value]
        return "\n".join(item for item in parts if item).strip()
    return ""


def _candidate_role(output: dict[str, Any]) -> str:
    role = str(output.get("role") or "").strip().lower()
    if role in {"caption", "description", "image_description"}:
        return "caption"
    if role in {"visible_text", "ocr", "text"}:
        return "visible_text"
    if role in {"dense_regions", "dense_region", "regions"}:
        return "dense_regions"
    return role or "unknown"


def _candidate_value(output: dict[str, Any]) -> str:
    value = output.get("text_or_structure", output.get("text"))
    return _text_value(value)


def _block_keys(block: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    values = [
        block.get("id"),
        block.get("candidate_item_id"),
        block.get("image_candidate_item_id"),
        block.get("image_sha256"),
    ]
    image = block.get("image")
    if isinstance(image, dict):
        values.extend((image.get("candidate_item_id"), image.get("sha256")))
    provenance = block.get("provenance")
    if isinstance(provenance, dict):
        values.extend(
            (provenance.get("image_sha256"), provenance.get("candidate_item_id"))
        )
    for value in values:
        if value:
            keys.add(str(value))
    return keys


def attach_image_candidate_bundle(
    document: dict[str, Any],
    bundle: dict[str, Any],
    *,
    allow_roles: set[str] | None = None,
) -> dict[str, Any]:
    """Attach exact-match bundle outputs without changing primary semantics.

    Candidate item ``id`` (or image hash) must be present on the normalized
    image block. Unmatched items are reported rather than guessed onto a
    nearby image. No image description, copy text, or score is promoted.
    """

    if not isinstance(document.get("blocks"), list):
        raise ValueError("Document blocks are missing")
    if not isinstance(bundle, dict):
        raise ValueError("Image candidate bundle must be an object")
    items = bundle.get("items")
    if not isinstance(items, list):
        raise ValueError("Image candidate bundle items are missing")
    roles = allow_roles or {"caption", "visible_text", "dense_regions"}

    by_key: dict[str, dict[str, Any]] = {}
    for block in document["blocks"]:
        if isinstance(block, dict) and block.get("type") == "image":
            for key in _block_keys(block):
                by_key.setdefault(key, block)

    matched = 0
    outputs = 0
    role_counts: Counter[str] = Counter()
    unmatched: list[str] = []
    field_names = {
        "caption": "image.alt",
        "visible_text": "image.visible_text",
        "dense_regions": "image.dense_regions",
    }
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        keys = {item_id} if item_id else set()
        if item.get("image_sha256"):
            keys.add(str(item["image_sha256"]))
        block = next((by_key[key] for key in keys if key in by_key), None)
        if block is None:
            unmatched.append(item_id or "<missing-id>")
            continue
        matched += 1
        item_outputs = 0
        for candidate in item.get("candidates", []):
            if not isinstance(candidate, dict):
                continue
            provider = str(candidate.get("provider") or "unknown")
            for output in candidate.get("outputs", []):
                if not isinstance(output, dict):
                    continue
                role = _candidate_role(output)
                if role not in roles:
                    continue
                value = _candidate_value(output)
                if not value:
                    continue
                field = field_names.get(role, "image.candidate")
                entry = {
                    "value": value,
                    "source": provider,
                    "method": "external-image-candidate-bundle",
                    "role": role,
                    "bundle_item_id": item_id,
                    "requires_review": True,
                    "selected": False,
                    "selection_status": "awaiting-independent-human-gold",
                }
                fields = block.get("field_candidates")
                if not isinstance(fields, dict):
                    fields = {}
                    block["field_candidates"] = fields
                fields.setdefault(field, []).append(entry)
                block.setdefault("candidate_alternatives", []).append(
                    {
                        "source": provider,
                        "source_index": provider,
                        "type": "image",
                        "value": value,
                        "candidate_fields": [field],
                        "role": role,
                        "bundle_item_id": item_id,
                        "agreement": "candidate-only",
                        "selected": False,
                        "selection_reason": "human-gold-required",
                        "requires_review": True,
                    }
                )
                outputs += 1
                item_outputs += 1
                role_counts[role] += 1
        if item_outputs:
            block["requires_review"] = True
            provenance = block.get("provenance")
            if not isinstance(provenance, dict):
                provenance = {}
                block["provenance"] = provenance
            provenance["image_candidate_bundle"] = "attached-unselected-review-candidates"

    summary = {
        "status": "ATTACHED_REVIEW_ONLY" if matched else "NO_EXACT_MATCHES",
        "bundle_status": str(bundle.get("status") or ""),
        "bundle_score_eligible": bool(bundle.get("score_eligible")),
        "bundle_promoted": bool(bundle.get("promoted")),
        "matched_items": matched,
        "unmatched_items": len(unmatched),
        "unmatched_item_ids": unmatched,
        "candidate_outputs": outputs,
        "role_counts": dict(sorted(role_counts.items())),
        "gold_used": False,
        "semantic_replacements": 0,
        "claim_boundary": (
            "Image-model outputs are attached as unselected review candidates. "
            "They do not change image descriptions, copy text, coverage metrics, "
            "or score eligibility until independent Human Gold is available."
        ),
    }
    document.setdefault("transcription", {})["image_candidate_bundle"] = summary
    return document


__all__ = ["attach_image_candidate_bundle"]
