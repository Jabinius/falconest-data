from __future__ import annotations

from benchmarks.reference_annotations import (
    normalize_reference_fields,
    reference_assessment,
    reference_path,
)
from benchmarks.research.top20 import LOCAL_PIPELINE, PUBLIC_TOOL, rank_candidates
from benchmarks.research.official_sets import official_omnidocbench_sets


def test_legacy_gold_path_is_exposed_as_ground_truth_path() -> None:
    value = normalize_reference_fields({"gold_path": "legacy/reference.json"})
    assert reference_path(value) == "legacy/reference.json"
    assert value["ground_truth_path"] == "legacy/reference.json"
    assert value["reference_kind"] == "ground_truth"


def test_top20_prefers_comparable_local_measurements() -> None:
    result = rank_candidates(
        [
            {"id": "external-only", "status": "planned", "upstream_omnidocbench_v1_6": {"overall": 99}},
            {
                "id": "local-measured",
                "status": "development-tested",
                "official_fact_score": {"passed": 9, "total": 10, "rate": 0.9},
            },
        ]
    )
    assert [item["id"] for item in result] == ["local-measured", "external-only"]
    assert result[0]["comparable_local_result"] is True
    assert result[1]["comparable_local_result"] is False


def test_public_tools_and_local_pipelines_have_independent_rankings() -> None:
    candidates = [
        {
            "id": "falconest-custom-pipeline",
            "source": "local://pipeline",
            "status": "tested",
            "official_fact_score": {"total": 10, "rate": 1.0},
        },
        {
            "id": "public-parser",
            "source": "https://example.invalid/parser",
            "status": "tested",
            "official_fact_score": {"total": 10, "rate": 0.8},
        },
    ]
    assert rank_candidates(candidates, group=LOCAL_PIPELINE)[0]["id"] == (
        "falconest-custom-pipeline"
    )
    assert rank_candidates(candidates, group=PUBLIC_TOOL)[0]["id"] == (
        "public-parser"
    )


def test_source_derived_textbook_reference_is_not_authoritative() -> None:
    assessment = reference_assessment(
        {
            "ground_truth_path": "benchmarks/gold-candidates/linear-algebra-strang-5e-source-ground-truth-v1.json",
            "status": "DRAFT_SOURCE_GROUNDED_NEEDS_REVIEW",
            "semantic_gold": False,
        }
    )
    assert assessment == {
        "available": True,
        "authoritative": False,
        "reason": "textbook_source_derived_reference",
    }


def test_nested_ground_truth_object_path_is_discovered() -> None:
    value = {
        "ground_truth": {
            "path": "benchmarks/external/omnidocbench-v1.7/dev-70.json",
            "status": "COMPLETED",
        }
    }
    assert reference_path(value).endswith("dev-70.json")
    assert reference_assessment(value)["authoritative"] is True


def test_official_omnidocbench_sets_are_formal_comparison_inputs() -> None:
    sets = official_omnidocbench_sets()
    assert {item["split"] for item in sets} == {"full", "dev", "holdout"}
    assert all(item["official_ground_truth"] for item in sets)
    assert all(item["formal_comparison_allowed"] for item in sets)
    assert next(item for item in sets if item["split"] == "dev")["page_count"] == 70
    assert next(item for item in sets if item["split"] == "dev")["official_split"] is False
    assert next(item for item in sets if item["split"] == "full")["official_split"] is True
