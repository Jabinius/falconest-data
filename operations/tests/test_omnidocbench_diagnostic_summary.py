from scripts.summarize_omnidocbench_diagnostic_methods import (
    delta,
    scorecard,
)


def test_scorecard_and_delta_preserve_metric_direction() -> None:
    report = {
        "official_summary": {
            "notebook_metric_summary": {
                "overall_notebook": 55.0,
                "metrics": {
                    "text_block_Edit_dist": {"raw": 0.2},
                    "display_formula_CDM": {"notebook_value": 90.0},
                    "table_TEDS": {"notebook_value": 60.0},
                    "table_TEDS_structure_only": {"notebook_value": 70.0},
                    "reading_order_Edit_dist": {"raw": 0.3},
                },
            }
        }
    }
    card = scorecard(report)
    assert card["overall_notebook"] == 55.0
    assert card["text_edit_distance"] == 0.2
    assert card["formula_cdm_percent"] == 90.0
    changes = delta(card, {**card, "overall_notebook": 50.0})
    assert changes["overall_notebook"] == 5.0
