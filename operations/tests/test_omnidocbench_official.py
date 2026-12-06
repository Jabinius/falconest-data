from __future__ import annotations

import json
from pathlib import Path

from scripts.evaluate_omnidocbench_official import (
    EVALUATOR_NETWORK,
    _expected_prediction_names,
    _prediction_inventory,
)


def test_official_evaluator_is_network_isolated() -> None:
    assert EVALUATOR_NETWORK == "none"


def test_official_inventory_keeps_missing_predictions(
    tmp_path: Path,
) -> None:
    gt = tmp_path / "dev.json"
    gt.write_text(
        json.dumps(
            [
                {"page_info": {"image_path": "images/a.png"}},
                {"page_info": {"image_path": "images/b.jpg"}},
            ]
        ),
        encoding="utf-8",
    )
    predictions = tmp_path / "predictions"
    predictions.mkdir()
    (predictions / "a.md").write_text("valid", encoding="utf-8")
    (predictions / "unexpected.md").write_text("extra", encoding="utf-8")

    expected = _expected_prediction_names(gt)
    inventory = _prediction_inventory(predictions, expected)

    assert expected == ["a.md", "b.md"]
    assert inventory["expected_count"] == 2
    assert inventory["present_count"] == 1
    assert inventory["missing"] == ["b.md"]
    assert inventory["unexpected"] == ["unexpected.md"]
    assert inventory["invalid_utf8"] == []
