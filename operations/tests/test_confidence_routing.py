from __future__ import annotations

from pipeline.routing.confidence import (
    ROUTING_POLICY_VERSION,
    annotate_document_routes,
    classify_block_route,
)


def test_formula_source_fallback_is_review_only_not_semantic_replacement() -> None:
    block = {
        "id": "f1",
        "type": "formula",
        "formula_visual_fallback": {"source_asset": "crop.png"},
        "latex": r"x^2",
    }

    route = classify_block_route(block)

    assert route["policy_version"] == ROUTING_POLICY_VERSION
    assert route["stage"] == "source-facsimile"
    assert route["selection_authority"] == "review-required"
    assert route["requires_review"] is True
    assert route["semantic_candidate_replacement_allowed"] is False
    assert route["confidence_threshold_applied"] is False


def test_cross_parser_consensus_preserves_primary_without_claiming_gold() -> None:
    block = {
        "id": "p1",
        "type": "paragraph",
        "text": "primary",
        "confidence": 0.95,
        "candidate_alternatives": [
            {"agreement": "exact", "value": "primary", "selected": False}
        ],
    }

    route = classify_block_route(block)

    assert route["stage"] == "primary-preserved-consensus"
    assert route["selection_authority"] == "primary-only"
    assert route["requires_review"] is False
    assert "not Gold" in route["reasons"][0]
    assert route["semantic_candidate_replacement_allowed"] is False


def test_unscored_primary_does_not_invent_confidence_threshold() -> None:
    route = classify_block_route(
        {"id": "p1", "type": "paragraph", "text": "text", "confidence": None}
    )

    assert route["stage"] == "primary-preserved-unscored"
    assert route["confidence_threshold_applied"] is False
    assert route["selection_authority"] == "primary-only"


def test_document_routing_summary_counts_review_paths_without_mutation() -> None:
    document = {
        "blocks": [
            {
                "id": "p1",
                "type": "paragraph",
                "text": "kept",
                "confidence": None,
            },
            {
                "id": "f1",
                "type": "formula",
                "latex": "candidate",
                "formula_visual_fallback": {"source_asset": "crop.png"},
                "natural_language": {
                    "text": "candidate",
                    "requires_review": False,
                },
            },
            {
                "id": "c1",
                "type": "table",
                "candidate_only": True,
                "suppressed": True,
            },
        ]
    }

    annotate_document_routes(document)

    assert document["blocks"][0]["text"] == "kept"
    assert document["blocks"][1]["latex"] == "candidate"
    assert document["routing"]["semantic_candidate_replacements"] == 0
    assert document["routing"]["review_block_count"] == 2
    assert document["routing"]["confidence_thresholds_frozen"] is False
    assert document["routing"]["stage_counts"] == {
        "primary-preserved-unscored": 1,
        "source-facsimile": 1,
        "suppressed-evidence": 1,
    }
