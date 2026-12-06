from __future__ import annotations

from scripts.analyze_omnidocbench_official_failures import (
    group_sample_scores,
    sample_page_name,
    worst,
)


def test_sample_page_name_strips_only_official_sample_suffix() -> None:
    assert sample_page_name("page-a.png_[12]") == "page-a.png"
    assert sample_page_name("page-a.png") == "page-a.png"
    assert sample_page_name("name_[x]") == "name_[x]"


def test_group_sample_scores_averages_each_page() -> None:
    assert group_sample_scores(
        {
            "a.png_[0]": 1.0,
            "a.png_[1]": 0.5,
            "b.png_[0]": 0.25,
        }
    ) == {"a.png": 0.75, "b.png": 0.25}
    assert group_sample_scores(
        {
            "a.png_[0]": {"TEDS": 1.0, "structure": 1.0},
            "a.png_[1]": {"TEDS": 0.5, "structure": 0.75},
        },
        "TEDS",
    ) == {"a.png": 0.75}


def test_worst_respects_metric_direction() -> None:
    pages = [
        {
            "id": "a",
            "image": "a.png",
            "source_pdf": "a.pdf",
            "attributes": {},
            "metrics": {"edit": 0.8, "score": 0.2},
            "raw_normalized_identical": True,
        },
        {
            "id": "b",
            "image": "b.png",
            "source_pdf": "b.pdf",
            "attributes": {},
            "metrics": {"edit": 0.1, "score": 0.9},
            "raw_normalized_identical": True,
        },
    ]
    assert worst(pages, "edit", higher_is_better=False)[0]["id"] == "a"
    assert worst(pages, "score", higher_is_better=True)[0]["id"] == "a"
