from __future__ import annotations

from scripts.analyze_gold_free_quality_probes import (
    binary_metrics,
    cross_validated_logistic,
    derive_probe,
    markdown_features,
    page_loss,
    roc_auc,
    spearman,
)


def test_markdown_probe_detects_structural_risks_without_gold() -> None:
    features = markdown_features("| a | b |\n| --- | --- |\n| c |\n$x")
    features.update(
        {
            "pdf_object_text_alnum_chars": 300,
            "pdf_image_xobjects": 0,
            "pdf_draw_xobject_operators": 0,
        }
    )
    probe = derive_probe(features)
    assert probe["gold_used"] is False
    assert probe["flags"]["object_text_omission"] is True
    assert probe["flags"]["table_column_inconsistency"] is True
    assert probe["flags"]["formula_delimiter_imbalance"] is True
    assert probe["recommended_route"] == "table_specialist"


def test_page_loss_ignores_missing_metric_axes() -> None:
    result = page_loss(
        {
            "text_edit_distance": None,
            "reading_order_edit_distance": 0.2,
            "table_teds": None,
            "formula_cdm": 0.95,
        }
    )
    assert result["table"] is None
    assert result["max"] == 0.2


def test_binary_metrics_auc_and_spearman_are_tie_aware() -> None:
    labels = [False, False, True, True]
    scores = [0.0, 1.0, 1.0, 2.0]
    metrics = binary_metrics(labels, [score >= 1 for score in scores])
    assert metrics["recall"] == 1.0
    assert metrics["precision"] == 2 / 3
    assert roc_auc(labels, scores) == 0.875
    correlation = spearman(scores, [0.0, 0.25, 0.75, 1.0])
    assert correlation is not None and correlation > 0.9


def test_cross_validated_candidate_is_deterministic_and_out_of_fold() -> None:
    ids = [f"page-{index}" for index in range(20)]
    labels = [index >= 10 for index in range(20)]
    vectors = [[float(index), float(index % 3)] for index in range(20)]
    first = cross_validated_logistic(ids, vectors, labels)
    second = cross_validated_logistic(ids, vectors, labels)
    assert first["fold_assignment"] == second["fold_assignment"]
    assert first["probabilities"] == second["probabilities"]
    assert len(first["probabilities"]) == 20
    assert all(summary["test_severe_pages"] > 0 for summary in first["folds"])
    assert roc_auc(labels, first["probabilities"]) is not None
