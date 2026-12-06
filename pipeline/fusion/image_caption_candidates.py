"""Build deterministic, review-only image caption candidates from nearby text."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from pipeline.fusion.image_candidates import attach_image_candidate_bundle


_CAPTION_PREFIX = re.compile(
    r"^(?:figure|fig\.?|chart)\s*[0-9A-Za-z]+(?:\s*[.:)\-]\s*|\s+).+",
    re.IGNORECASE,
)


def _is_caption_like(value: Any, *, max_characters: int = 120) -> bool:
    text = " ".join(str(value or "").split())
    if not text or len(text) > max_characters:
        return False
    if text[0] in {"图", "圖"}:
        # Require an identifier after 图/圖; plain prose such as “如图所示”
        # must never become an image caption candidate.
        return bool(re.match(r"^[图圖]\s*[0-9A-Za-z一二三四五六七八九十-]+", text))
    return bool(_CAPTION_PREFIX.match(text))


def _reading_gap(image: dict[str, Any], caption: dict[str, Any]) -> int:
    return abs(
        int(image.get("reading_order") or 0)
        - int(caption.get("reading_order") or 0)
    )


def _bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        left, top, right, bottom = (float(item) for item in value)
    except (TypeError, ValueError):
        return None
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def _geometry_tie_break(
    caption: dict[str, Any],
    images: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve a reading-order tie only with strict same-page bbox evidence."""

    caption_box = _bbox(caption.get("bbox"))
    if caption_box is None:
        return []
    c_left, c_top, c_right, c_bottom = caption_box
    scored: list[tuple[tuple[float, float], dict[str, Any]]] = []
    for image in images:
        image_box = _bbox(image.get("bbox"))
        if image_box is None:
            continue
        i_left, i_top, i_right, i_bottom = image_box
        overlap = max(0.0, min(c_right, i_right) - max(c_left, i_left))
        if overlap <= 0:
            continue
        image_width = max(i_right - i_left, 1.0)
        overlap_ratio = overlap / image_width
        if c_top >= i_bottom:
            vertical_gap = c_top - i_bottom
        elif i_top >= c_bottom:
            vertical_gap = i_top - c_bottom
        else:
            vertical_gap = 0.0
        # Prefer more horizontal overlap, then the closest vertical caption.
        scored.append(((round(overlap_ratio, 6), -round(vertical_gap, 6)), image))
    if not scored:
        return []
    best_score = max(score for score, _ in scored)
    return [image for score, image in scored if score == best_score]


def build_nearby_caption_bundle(
    document: dict[str, Any],
    *,
    max_reading_gap: int = 2,
) -> dict[str, Any]:
    """Return strict same-page caption candidates without selecting any value.

    A caption is eligible only when it is short, starts with an explicit figure
    marker, and has exactly one nearest image within ``max_reading_gap`` blocks.
    Reading-order ties may be resolved only by a unique same-page bounding-box
    horizontal overlap; unresolved ties are recorded as ambiguous and omitted.
    This avoids attaching one caption to two adjacent figures merely because
    they are close in reading order.
    """

    blocks = document.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("Document blocks are missing")
    images = [
        block
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "image"
    ]
    images_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for image in images:
        images_by_page[int(image.get("page") or 0)].append(image)

    eligible_captions = [
        block
        for block in blocks
        if isinstance(block, dict)
        and block.get("type") in {"paragraph", "heading"}
        and _is_caption_like(block.get("text") or block.get("markdown"))
    ]
    items: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    assigned_images: set[str] = set()
    for caption in eligible_captions:
        page_images = [
            image
            for image in images_by_page.get(int(caption.get("page") or 0), [])
            if _reading_gap(image, caption) <= max_reading_gap
        ]
        if not page_images:
            continue
        distances = [_reading_gap(image, caption) for image in page_images]
        nearest_distance = min(distances)
        nearest = [
            image
            for image, distance in zip(page_images, distances)
            if distance == nearest_distance
        ]
        match_mode = "same-page-nearest-reading-order"
        if len(nearest) > 1:
            geometry_nearest = _geometry_tie_break(caption, nearest)
            if geometry_nearest:
                nearest = geometry_nearest
                match_mode = "same-page-reading-order-tie-broken-by-bbox"
        caption_id = str(caption.get("id") or "<missing-caption-id>")
        caption_text = " ".join(
            str(caption.get("text") or caption.get("markdown") or "").split()
        )
        if len(nearest) != 1:
            ambiguous.append(
                {
                    "caption_block_id": caption_id,
                    "text": caption_text,
                    "image_block_ids": [str(image.get("id") or "") for image in nearest],
                    "reading_gap": nearest_distance,
                    "reason": "nearest-image-tie",
                }
            )
            continue
        image = nearest[0]
        image_id = str(image.get("id") or "")
        if not image_id:
            continue
        if image_id in assigned_images:
            ambiguous.append(
                {
                    "caption_block_id": caption_id,
                    "text": caption_text,
                    "image_block_ids": [image_id],
                    "reading_gap": nearest_distance,
                    "reason": "multiple-caption-candidates-for-image",
                }
            )
            continue
        assigned_images.add(image_id)
        items.append(
            {
                "id": image_id,
                "candidates": [
                    {
                        "provider": "deterministic-nearby-caption-v1",
                        "outputs": [
                            {
                                "role": "caption",
                                "text": caption_text,
                                "provenance": {
                                    "method": "same-page-nearest-reading-order",
                                    "match_mode": match_mode,
                                    "caption_block_id": caption_id,
                                    "image_block_id": image_id,
                                    "reading_gap": nearest_distance,
                                    "requires_human_gold": True,
                                },
                            }
                        ],
                    }
                ],
            }
        )

    return {
        "schema_version": "falconest-image-caption-candidates-1.0",
        "status": "CANDIDATES_ONLY",
        "items": items,
        "eligible_caption_blocks": len(eligible_captions),
        "matched_items": len(items),
        "ambiguous_caption_blocks": len(ambiguous),
        "ambiguous": ambiguous,
        "automatic_selection_performed": False,
        "score_eligible": False,
        "promoted": False,
        "claim_boundary": (
            "Deterministic nearby-caption candidates are review evidence only. "
            "They never replace image semantics, copy text, coverage, or scores "
            "without independent Human Gold."
        ),
    }


def attach_nearby_caption_candidates(document: dict[str, Any]) -> dict[str, Any]:
    """Attach the strict bundle through the common review-only fusion contract."""

    bundle = build_nearby_caption_bundle(document)
    attach_image_candidate_bundle(document, bundle, allow_roles={"caption"})
    document.setdefault("transcription", {})[
        "nearby_image_caption_candidates"
    ] = {
        "status": bundle["status"],
        "eligible_caption_blocks": bundle["eligible_caption_blocks"],
        "matched_items": bundle["matched_items"],
        "ambiguous_caption_blocks": bundle["ambiguous_caption_blocks"],
        "automatic_selection_performed": False,
        "score_eligible": False,
        "claim_boundary": bundle["claim_boundary"],
    }
    return document


__all__ = [
    "attach_nearby_caption_candidates",
    "build_nearby_caption_bundle",
]
