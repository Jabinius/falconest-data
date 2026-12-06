from __future__ import annotations

from pipeline.fusion.image_caption_candidates import (
    attach_nearby_caption_candidates,
    build_nearby_caption_bundle,
)


def _document() -> dict:
    return {
        "blocks": [
            {"id": "p1-img-a", "type": "image", "page": 1, "reading_order": 0, "image": {"alt": ""}},
            {"id": "p1-caption-a", "type": "paragraph", "page": 1, "reading_order": 1, "text": "Figure 1. A test chart."},
            {"id": "p1-img-b", "type": "image", "page": 1, "reading_order": 3, "image": {"alt": ""}},
            {"id": "p1-caption-ambiguous", "type": "paragraph", "page": 1, "reading_order": 4, "text": "图2"},
            {"id": "p1-img-c", "type": "image", "page": 1, "reading_order": 5, "image": {"alt": ""}},
            {"id": "p1-prose", "type": "paragraph", "page": 1, "reading_order": 6, "text": "如图所示，这是一段正文，不是题注。"},
        ]
    }


def test_nearby_caption_bundle_uses_unique_nearest_image_only() -> None:
    bundle = build_nearby_caption_bundle(_document())

    assert bundle["status"] == "CANDIDATES_ONLY"
    assert bundle["matched_items"] == 1
    assert bundle["ambiguous_caption_blocks"] == 1
    assert bundle["score_eligible"] is False
    assert bundle["automatic_selection_performed"] is False
    assert bundle["items"][0]["id"] == "p1-img-a"
    assert bundle["items"][0]["candidates"][0]["outputs"][0]["text"] == (
        "Figure 1. A test chart."
    )


def test_nearby_caption_attachment_is_review_only_and_preserves_primary_alt() -> None:
    document = _document()
    attach_nearby_caption_candidates(document)

    image = document["blocks"][0]
    assert image["image"]["alt"] == ""
    candidate = image["field_candidates"]["image.alt"][0]
    assert candidate["selected"] is False
    assert candidate["requires_review"] is True
    assert image["candidate_alternatives"][0]["selected"] is False
    assert document["transcription"]["nearby_image_caption_candidates"]["matched_items"] == 1
