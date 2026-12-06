import json
from pathlib import Path

import pytest

from scripts.analyze_pdf_time_budget_frontier import (
    load_actual_throughput,
    optimize_page_routes,
)


def _profile(
    name: str,
    *,
    seconds: tuple[float, float],
    passed: tuple[set[str], set[str]],
    overhead: float = 0,
) -> dict:
    pages = ("pdfs/a.pdf", "pdfs/b.pdf")
    return {
        "name": name,
        "startup_overhead_seconds": overhead,
        "page_seconds": dict(zip(pages, seconds, strict=True)),
        "passed_ids_by_page": dict(zip(pages, passed, strict=True)),
        "fact_ids_by_page": {
            "pdfs/a.pdf": {"a1", "a2"},
            "pdfs/b.pdf": {"b1", "b2"},
        },
    }


def test_budget_router_accounts_for_first_use_overhead() -> None:
    fast = _profile(
        "fast",
        seconds=(1, 1),
        passed=({"a1"}, {"b1"}),
        overhead=1,
    )
    accurate = _profile(
        "accurate",
        seconds=(3, 3),
        passed=({"a1", "a2"}, {"b1", "b2"}),
    )

    result = optimize_page_routes(
        [fast, accurate],
        5,
        allow_fact_union=False,
    )

    assert result["passed"] == 3
    assert result["seconds"] <= 5
    assert result["gold_used_for_route_optimization"] is True
    assert result["deployable"] is False


def test_fact_union_is_explicitly_diagnostic() -> None:
    left = _profile(
        "left",
        seconds=(1, 1),
        passed=({"a1"}, {"b1"}),
    )
    right = _profile(
        "right",
        seconds=(1, 1),
        passed=({"a2"}, {"b2"}),
    )

    result = optimize_page_routes(
        [left, right],
        4,
        allow_fact_union=True,
    )

    assert result["passed"] == 4
    assert result["kind"] == "fact-union-oracle"
    assert result["deployable"] is False


def test_actual_throughput_requires_complete_100_page_evidence(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "benchmarks" / "runs" / "actual"
    validation_dir = run_dir / "validation"
    validation_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(
        json.dumps(
            {
                "status": "COMPLETED",
                "elapsed_seconds": 140.11,
                "source_sha256": "source-hash",
            }
        ),
        encoding="utf-8",
    )
    (validation_dir / "report.json").write_text(
        json.dumps(
            {
                "source": {"page_count": 100},
                "summary": {"pass": 18, "warn": 3, "fail": 0},
                "metrics": {
                    "represented_page_count": 100,
                    "formula_count": 3734,
                },
                "checks": [
                    {
                        "status": "PASS",
                        "name": "replacement_characters",
                        "detail": "0",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = load_actual_throughput(
        tmp_path,
        "benchmarks/runs/actual",
        budget_seconds=1800,
        cold_start_seconds=71,
    )

    assert result["represented_pages"] == 100
    assert result["within_budget_including_cold_start"] is True
    assert result["cold_start_plus_conversion_seconds"] == pytest.approx(211.11)
    assert result["replacement_characters"] == "0"
