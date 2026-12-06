"""Deterministic local candidate ranking.

This is deliberately small: public benchmark claims are displayed as
references, while the active list is ordered only by comparable local
measurements.  A candidate without a complete local measurement remains
visible but cannot displace a measured candidate.
"""

from __future__ import annotations

from typing import Any, Iterable


PUBLIC_TOOL = "public_tool"
LOCAL_PIPELINE = "local_pipeline"


def comparison_group(candidate: dict[str, Any]) -> str:
    """Classify candidates by lineage, not by where they were executed."""

    explicit = str(candidate.get("comparison_group") or "").strip().lower()
    if explicit in {PUBLIC_TOOL, LOCAL_PIPELINE}:
        return explicit
    candidate_id = str(candidate.get("id") or "").lower()
    source = str(candidate.get("source") or "").lower()
    if candidate_id.startswith("falconest-") or source.startswith("local://"):
        return LOCAL_PIPELINE
    return PUBLIC_TOOL


def _local_measurement(candidate: dict[str, Any]) -> tuple[float | None, int, float | None]:
    score = candidate.get("official_fact_score")
    if isinstance(score, dict) and score.get("rate") is not None:
        try:
            return float(score["rate"]), int(score.get("total") or 0), _elapsed(candidate)
        except (TypeError, ValueError):
            pass
    evaluation = candidate.get("fact_evaluation")
    if isinstance(evaluation, dict):
        try:
            total = int(evaluation.get("total") or 0)
            passed = float(evaluation.get("failure_closed_passed") or 0)
            comparable = evaluation.get("comparable") is True
            if comparable and total:
                return passed / total, total, _elapsed(candidate)
        except (TypeError, ValueError):
            pass
    return None, 0, _elapsed(candidate)


def _elapsed(candidate: dict[str, Any]) -> float | None:
    for key in ("elapsed_seconds", "mean_seconds_per_page"):
        value = candidate.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    runtime = candidate.get("runtime")
    if isinstance(runtime, dict) and runtime.get("wall_seconds") is not None:
        try:
            return float(runtime["wall_seconds"])
        except (TypeError, ValueError):
            return None
    return None


def rank_candidates(
    candidates: Iterable[dict[str, Any]],
    limit: int = 20,
    group: str | None = None,
) -> list[dict[str, Any]]:
    """Return a stable, evidence-aware ranking for the operations console."""

    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        candidate_group = comparison_group(candidate)
        if group is not None and candidate_group != group:
            continue
        score, measured_total, elapsed = _local_measurement(candidate)
        status = str(candidate.get("status") or "unknown")
        comparable = score is not None and measured_total > 0
        if "incomplete" in status or "no-output" in status or "excluded" in status:
            comparable = False
        rows.append(
            {
                "id": str(candidate.get("id") or ""),
                "comparison_group": candidate_group,
                "status": status,
                "comparable_local_result": comparable,
                "local_score": round(score, 8) if score is not None else None,
                "measured_items": measured_total,
                "elapsed_seconds": elapsed,
                "external_reference": candidate.get("upstream_omnidocbench_v1_6"),
                "finding": candidate.get("finding"),
                "source": candidate.get("source"),
            }
        )
    rows.sort(
        key=lambda item: (
            not item["comparable_local_result"],
            -(
                item["local_score"]
                if item["local_score"] is not None
                else -1.0
            ),
            -(item["measured_items"] or 0),
            item["elapsed_seconds"] if item["elapsed_seconds"] is not None else float("inf"),
            item["id"],
        )
    )
    for index, item in enumerate(rows[:limit], start=1):
        item["rank"] = index
    return rows[:limit]
