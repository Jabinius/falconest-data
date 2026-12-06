from __future__ import annotations

from pipeline.fusion.residual_fields import (
    _overlapping_text_duplicates,
    _token_f1,
    apply_source_grounded_image_text,
)


def test_overlapping_text_duplicate_gate_rejects_image_crop_leakage() -> None:
    image = {"id": "image-1", "type": "image", "page": 1, "bbox": [100, 100, 500, 500]}
    document = {
        "blocks": [
            image,
            {
                "id": "paragraph-1",
                "type": "paragraph",
                "page": 1,
                "bbox": [250, 200, 480, 300],
                "text": "Explain without determinants why this matrix is invertible.",
            },
        ]
    }
    assert _overlapping_text_duplicates(
        document,
        image,
        "Explain without determinants why this matrix is invertible.",
        similarity_threshold=0.9,
        token_f1_threshold=0.85,
    ) == ["paragraph-1"]


def test_token_f1_ignores_pdf_object_order_but_not_missing_content() -> None:
    assert _token_f1(
        "Explain without determinants why this matrix is invertible",
        "determinants without Explain this matrix why invertible is",
    ) == 1.0
    assert _token_f1("x y z", "x y") < 0.85


def test_apply_source_grounded_image_text_never_selects_non_text_semantics() -> None:
    document = {
        "source": {"sha256": "abc", "page_count": 1},
        "blocks": [
            {
                "id": "image-1",
                "type": "image",
                "page": 1,
                "image": {"alt": "Image on page 1"},
                "natural_language": {"text": "missing", "complete": False, "requires_review": True},
            }
        ],
    }
    evaluation = {
        "records": [
            {
                "block_id": "image-1",
                "accepted": True,
                "source_object_text": "x = 4",
                "ocr": "x=4",
                "normalized_similarity": 1.0,
            }
        ],
        "summary": {"image_ocr_candidates": 1},
        "claim_boundary": "text only",
    }
    result = apply_source_grounded_image_text(document, evaluation)
    block = result["blocks"][0]
    assert block["image"]["alt"] == "Image on page 1"
    assert "visible_text" not in block["image"]
    candidate = block["field_candidates"]["image.visible_text"][0]
    assert candidate["selected"] is True
    assert candidate["value"] == "x=4"
    assert candidate["source_object_text"] == "x = 4"
    assert block["natural_language"]["source"] == "derived"
    assert result["source_grounded_image_text"]["selected_fields"] == 1
    assert result["source_grounded_image_text"]["non_text_semantics_selected"] == 0
