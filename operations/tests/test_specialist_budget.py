from __future__ import annotations

from pipeline.routing.specialist_budget import schedule_dense_tiny_glm450


def _page(page: int, *, dense: bool, ink: float = 0.5) -> dict:
    return {
        "page": page,
        "risks": {"dense_tiny_raster": dense},
        "raster_features": {
            "ink_ratio": ink,
            "components_per_megapixel": 5000,
            "active_row_ratio": 1.0,
        },
    }


def test_scheduler_caps_all_dense_100_page_document_below_hard_budget() -> None:
    result = schedule_dense_tiny_glm450([_page(page, dense=True) for page in range(1, 101)])
    assert result["capacity"] == 40
    assert len(result["selected_pages"]) == 40
    assert len(result["deferred_pages"]) == 60
    assert result["budget"]["conservative_seconds"] < 1800
    assert result["budget"]["within_budget"] is True
    assert result["gold_used"] is False


def test_scheduler_selects_single_dense_page_in_seven_page_diagnostic() -> None:
    pages = [_page(page, dense=page == 3) for page in range(1, 8)]
    result = schedule_dense_tiny_glm450(pages)
    assert result["selected_pages"] == [3]
    assert result["deferred_pages"] == []
    assert result["budget"]["within_budget"] is True


def test_scheduler_ranks_without_gold_and_uses_page_tie_break() -> None:
    pages = [_page(2, dense=True, ink=0.4), _page(1, dense=True, ink=0.8)]
    result = schedule_dense_tiny_glm450(
        pages,
        maximum_specialist_share=1.0,
        baseline_seconds_per_page=0,
        reserve_ratio=0,
    )
    assert result["candidate_pages"] == [1, 2]
