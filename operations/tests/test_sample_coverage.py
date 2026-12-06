from __future__ import annotations

from pathlib import Path

from scripts.analyze_sample_coverage import analyze


ROOT = Path(__file__).resolve().parents[1]


def test_public_sample_coverage_report_keeps_claim_boundary() -> None:
    report = analyze(
        ROOT / "benchmarks/external/omnidocbench-v1.7/subset-120.json",
        ROOT / "benchmarks/external/olmocr-bench/subset-21.json",
    )

    assert report["corpora"]["total_public_pages"] == 141
    assert report["corpora"]["development_pages"] == 84
    assert report["corpora"]["frozen_holdout_pages"] == 57
    assert report["summary"][
        "sample_set_sufficient_to_falsify_universal_100_percent"
    ] is True
    assert report["summary"][
        "sample_set_sufficient_to_prove_universal_100_percent"
    ] is False
    assert report["formal_conversion_evaluation"][
        "currently_scored_comparable_pages"
    ] == 14
    long_documents = next(
        axis
        for axis in report["axes"]
        if axis["axis"] == "complete_long_documents"
    )
    assert long_documents["observed_pages"] == 0
    assert long_documents["target_met"] is False


def test_coverage_report_does_not_treat_complete_predictions_as_a_score(
    tmp_path: Path,
) -> None:
    conversion = tmp_path / "conversion.json"
    conversion.write_text(
        '{"status":"COMPLETED","expected_documents":70,'
        '"completed_documents":70}',
        encoding="utf-8",
    )
    official = tmp_path / "official.json"
    official.write_text(
        '{"status":"FAILED","prediction_inventory":{'
        '"expected_count":70,"present_count":70},'
        '"official_metrics":null}',
        encoding="utf-8",
    )

    report = analyze(
        ROOT / "benchmarks/external/omnidocbench-v1.7/subset-120.json",
        ROOT / "benchmarks/external/olmocr-bench/subset-21.json",
        omnidoc_conversion_experiment_path=conversion,
        omnidoc_official_report_path=official,
    )
    formal = report["formal_conversion_evaluation"]

    assert formal["omnidocbench_conversion_completed_pages"] == 70
    assert formal["omnidocbench_predictions_present"] == 70
    assert formal["omnidocbench_official_score_available"] is False
    assert (
        formal["omnidocbench_official_evaluation_status"]
        == "PREDICTIONS_COMPLETE_OFFICIAL_EVALUATOR_BLOCKED"
    )
