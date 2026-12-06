from __future__ import annotations

from scripts.analyze_omnidocbench_cross_parser_complementarity import (
    compare_quality,
    disagreement_features,
    token_jaccard,
)


def test_quality_comparison_uses_only_shared_official_axes() -> None:
    result = compare_quality(
        {"text": 0.8, "reading_order": 0.7, "table": None, "formula": 0.9},
        {"text": 0.9, "reading_order": 0.6, "table": 1.0, "formula": 0.9},
    )
    assert result["axes"] == ["text", "reading_order", "formula"]
    assert result["axis_deltas"]["text"] > 0
    assert "table" not in result["axis_deltas"]


def test_disagreement_features_are_gold_free_and_fixed_width() -> None:
    features, vector = disagreement_features(
        "# T\n\n| a | b |\n|---|---|\n$x$", "# T\n\na b\n$x+y$"
    )
    assert len(features) == len(vector) == 12
    assert "token_jaccard" in features
    assert not any("gold" in name for name in features)
    assert token_jaccard("alpha beta", "beta gamma") == 1 / 3
