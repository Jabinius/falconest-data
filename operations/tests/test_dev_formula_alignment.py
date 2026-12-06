from __future__ import annotations

from pathlib import Path

from scripts.evaluate_dev_formula_alignment import evaluate


ROOT = Path(__file__).resolve().parents[1]


def test_selected8_formula_alignment_is_explicitly_non_scoring() -> None:
    result = evaluate(
        document_path=(
            ROOT
            / "benchmarks/runs/resilient-selected8-composite-20260806-vllm-fixed"
            / "resilient-selected8-composite-20260806-vllm-fixed/document.json"
        ),
        annotation_path=ROOT / "benchmarks/external/omnidocbench-v1.7/OmniDocBench.json",
        source_id="page-21ad32ba-fd62-43e5-964a-f5e95c0e0441",
        composite_page=6,
    )
    assert result["status"] == "COMPLETED_NON_SCORING_DEVELOPMENT_DIAGNOSTIC"
    assert result["reference"]["formulas"] == 9
    assert result["candidate"]["formula_blocks"] == 5
    assert result["metrics"]["expanded_reference_matched"] == 8
    assert result["metrics"]["expanded_reference_coverage"] == 8 / 9
    assert result["gold_used_at_inference"] is False
    assert result["holdout"] is False
    assert result["score_eligible"] is False
