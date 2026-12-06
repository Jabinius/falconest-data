from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _axis(
    name: str,
    target: int,
    observed: int,
    *,
    evidence: str,
    comparability: str = "direct",
    note: str = "",
) -> dict[str, Any]:
    directly_comparable = comparability == "direct"
    return {
        "axis": name,
        "target_pages": target,
        "observed_pages": observed,
        "gap_pages": max(0, target - observed),
        "comparability": comparability,
        "target_met": observed >= target if directly_comparable else None,
        "evidence": evidence,
        "note": note,
    }


def analyze(
    omnidoc_subset_path: Path,
    olmocr_subset_path: Path,
    *,
    omnidoc_conversion_experiment_path: Path | None = None,
    omnidoc_official_report_path: Path | None = None,
    synthetic_challenge_manifest_path: Path | None = None,
    synthetic_source_validation_path: Path | None = None,
    synthetic_visual_qa_path: Path | None = None,
) -> dict[str, Any]:
    omni = _read_json(omnidoc_subset_path)
    olmocr = _read_json(olmocr_subset_path)
    coverage = omni["coverage"]["all"]
    conversion = (
        _read_json(omnidoc_conversion_experiment_path)
        if omnidoc_conversion_experiment_path
        and omnidoc_conversion_experiment_path.is_file()
        else {}
    )
    official = (
        _read_json(omnidoc_official_report_path)
        if omnidoc_official_report_path
        and omnidoc_official_report_path.is_file()
        else {}
    )
    synthetic = (
        _read_json(synthetic_challenge_manifest_path)
        if synthetic_challenge_manifest_path
        and synthetic_challenge_manifest_path.is_file()
        else {}
    )
    synthetic_source_validation = (
        _read_json(synthetic_source_validation_path)
        if synthetic_source_validation_path
        and synthetic_source_validation_path.is_file()
        else {}
    )
    synthetic_visual_qa = (
        _read_json(synthetic_visual_qa_path)
        if synthetic_visual_qa_path and synthetic_visual_qa_path.is_file()
        else {}
    )
    inventory = official.get("prediction_inventory")
    inventory = inventory if isinstance(inventory, dict) else {}
    official_metrics = official.get("official_metrics")
    if official.get("status") == "COMPLETED" and isinstance(
        official_metrics, dict
    ):
        official_status = "COMPLETED"
    elif (
        official.get("status") == "FAILED"
        and int(inventory.get("present_count") or 0)
        == int(inventory.get("expected_count") or -1)
        and int(inventory.get("expected_count") or 0) > 0
    ):
        official_status = (
            "PREDICTIONS_COMPLETE_OFFICIAL_EVALUATOR_BLOCKED"
        )
    else:
        official_status = "NOT_COMPLETED"

    def count(key: str) -> int:
        return int(coverage.get(key) or 0)

    axes = [
        _axis(
            "simplified_chinese",
            30,
            count("language:simplified_chinese"),
            evidence="OmniDocBench language tag",
        ),
        _axis(
            "english",
            30,
            count("language:english"),
            evidence="OmniDocBench language tag",
        ),
        _axis(
            "mixed_script",
            30,
            count("language:en_ch_mixed"),
            evidence="OmniDocBench language tag",
        ),
        _axis(
            "traditional_chinese",
            15,
            count("language:traditional_chinese"),
            evidence="OmniDocBench language tag",
        ),
        _axis(
            "non_cjk_multilingual",
            15,
            count("language:other"),
            evidence="OmniDocBench broad other-language tag",
            comparability="lower-bound-proxy",
            note="The broad tag does not prove script-family diversity.",
        ),
        _axis(
            "single_column",
            20,
            count("layout:single_column"),
            evidence="OmniDocBench layout tag",
        ),
        _axis(
            "regular_multi_column",
            25,
            count("layout:double_column")
            + count("layout:three_column")
            + count("layout:1andmore_column"),
            evidence="Sum of disjoint OmniDocBench layout tags",
        ),
        _axis(
            "asymmetric_or_sidebar",
            20,
            count("layout:other_layout"),
            evidence="OmniDocBench other_layout tag",
            comparability="weak-proxy",
            note="Other layout is broader than asymmetric/sidebar.",
        ),
        _axis(
            "degradation",
            30,
            count("special:fuzzy_scan")
            + count("special:geometric_deformation")
            + count("special:transparent_pages"),
            evidence="Sum of overlapping special-issue counts",
            comparability="upper-bound-proxy",
            note="Pages can carry multiple tags, so the unique-page count may be lower.",
        ),
        _axis(
            "math",
            45,
            count("content:formula"),
            evidence="OmniDocBench formula-content tag",
        ),
        _axis(
            "advanced_formula_layout",
            20,
            count("content:formula-dense"),
            evidence="OmniDocBench formula-dense tag",
            comparability="weak-proxy",
            note="Density does not guarantee cases, matrices, tensors, or limits.",
        ),
        _axis(
            "chemistry_rtl_unusual_math",
            12,
            0,
            evidence="No explicit public-subset tag",
            comparability="unmeasured",
        ),
        _axis(
            "tables",
            40,
            count("content:table"),
            evidence="OmniDocBench table-content tag",
        ),
        _axis(
            "cross_page_tables",
            4,
            0,
            evidence="All selected public files are one-page PDFs",
        ),
        _axis(
            "figures_and_visual_regions",
            40,
            count("content:figure"),
            evidence="OmniDocBench figure-content tag",
        ),
        _axis(
            "forms_signatures_handwriting_marginalia",
            25,
            count("special:handwriting"),
            evidence="Only handwriting is explicitly tagged",
            comparability="lower-bound-proxy",
        ),
        _axis(
            "font_style_link_selectable_spans",
            30,
            0,
            evidence="No style/span Gold in either public subset",
            comparability="unmeasured",
        ),
        _axis(
            "hidden_transparent_prompt_injection",
            15,
            count("special:transparent_pages"),
            evidence="Transparent-page proxy only",
            comparability="lower-bound-proxy",
            note="Hidden/off-page text and prompt-injection behavior are unmeasured.",
        ),
        _axis(
            "complete_long_documents",
            4,
            0,
            evidence="Public frozen corpus consists of one-page evaluation files",
        ),
    ]
    direct_axes = [axis for axis in axes if axis["comparability"] == "direct"]
    synthetic_challenge_coverage: dict[str, Any] | None = None
    if synthetic:
        provenance = synthetic.get("provenance")
        provenance = provenance if isinstance(provenance, dict) else {}
        summary = synthetic.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        synthetic_challenge_coverage = {
            "suite_id": synthetic.get("suite_id"),
            "generator_version": synthetic.get("generator_version"),
            "status": synthetic.get("status"),
            "provenance": provenance,
            "summary": summary,
            "axis_coverage": synthetic.get("axis_coverage") or {},
            "source_validation": {
                "status": synthetic_source_validation.get("status"),
                "passed": synthetic_source_validation.get("passed"),
            },
            "visual_qa": {
                "status": synthetic_visual_qa.get("status"),
                "passed": synthetic_visual_qa.get("passed"),
            },
            "internal_experiment_eligible": bool(
                synthetic_source_validation.get("passed")
                and synthetic_visual_qa.get("passed")
                and not provenance.get("public_benchmark")
                and not provenance.get("holdout")
            ),
            "public_counts_unchanged": True,
            "public_ranking_eligible": False,
            "claim_boundary": (
                "Synthetic coverage is reported separately. It closes known "
                "development-test gaps but cannot prove real-world "
                "generalization and is excluded from public benchmark counts."
            ),
        }

    return {
        "schema_version": "1.0",
        "status": "COMPLETED_WITH_GAPS",
        "scope": (
            "Coverage planning only. It does not inspect prediction errors and "
            "does not use frozen holdout outcomes for tuning."
        ),
        "corpora": {
            "omnidocbench_pages": int(omni["selection"]["count"]),
            "olmocr_pages": int(olmocr["selection"]["count"]),
            "total_public_pages": int(omni["selection"]["count"])
            + int(olmocr["selection"]["count"]),
            "development_pages": int(omni["selection"]["dev_count"])
            + int(olmocr["selection"]["dev_count"]),
            "frozen_holdout_pages": int(omni["selection"]["holdout_count"])
            + int(olmocr["selection"]["holdout_count"]),
            "complete_long_documents": 0,
        },
        "formal_conversion_evaluation": {
            "currently_scored_comparable_pages": 14,
            "currently_scored_fact_tests": 191,
            "omnidocbench_dev_pages_prepared": int(
                omni["selection"]["dev_count"]
            ),
            "omnidocbench_conversion_expected_pages": int(
                conversion.get("expected_documents") or 0
            ),
            "omnidocbench_conversion_completed_pages": int(
                conversion.get("completed_documents") or 0
            ),
            "omnidocbench_predictions_present": int(
                inventory.get("present_count") or 0
            ),
            "omnidocbench_official_score_available": isinstance(
                official_metrics, dict
            ),
            "omnidocbench_official_evaluation_status": official_status,
        },
        "axes": axes,
        "summary": {
            "direct_axes": len(direct_axes),
            "direct_axes_meeting_target": sum(
                axis["target_met"] is True for axis in direct_axes
            ),
            "direct_axes_below_target": sum(
                axis["target_met"] is False for axis in direct_axes
            ),
            "proxy_or_unmeasured_axes": len(axes) - len(direct_axes),
            "unmeasured_axes": sum(
                axis["comparability"] == "unmeasured" for axis in axes
            ),
            "sample_set_sufficient_to_falsify_universal_100_percent": True,
            "sample_set_sufficient_to_prove_universal_100_percent": False,
        },
        "synthetic_challenge_coverage": synthetic_challenge_coverage,
        "priority_gaps": [
            "mixed-script, Traditional Chinese, and non-CJK multilingual pages",
            "chemistry, RTL, and unusual Unicode math",
            "cross-page tables and complete 100-500-page documents",
            "forms, signatures, handwriting, and marginalia",
            "font/style/link/selectable-span Gold",
            "hidden/off-page text, prompt injection, and adversarial degradations",
            "editable HTML DOM and cross-renderer screenshot Gold",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Quantify public PDF benchmark coverage against target axes."
    )
    parser.add_argument("omnidoc_subset", type=Path)
    parser.add_argument("olmocr_subset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--omnidoc-conversion-experiment", type=Path)
    parser.add_argument("--omnidoc-official-report", type=Path)
    parser.add_argument("--synthetic-challenge-manifest", type=Path)
    parser.add_argument("--synthetic-source-validation", type=Path)
    parser.add_argument("--synthetic-visual-qa", type=Path)
    args = parser.parse_args()
    report = analyze(
        args.omnidoc_subset.resolve(),
        args.olmocr_subset.resolve(),
        omnidoc_conversion_experiment_path=(
            args.omnidoc_conversion_experiment.resolve()
            if args.omnidoc_conversion_experiment
            else None
        ),
        omnidoc_official_report_path=(
            args.omnidoc_official_report.resolve()
            if args.omnidoc_official_report
            else None
        ),
        synthetic_challenge_manifest_path=(
            args.synthetic_challenge_manifest.resolve()
            if args.synthetic_challenge_manifest
            else None
        ),
        synthetic_source_validation_path=(
            args.synthetic_source_validation.resolve()
            if args.synthetic_source_validation
            else None
        ),
        synthetic_visual_qa_path=(
            args.synthetic_visual_qa.resolve()
            if args.synthetic_visual_qa
            else None
        ),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
