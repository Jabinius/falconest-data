from __future__ import annotations

import math
from typing import Any


SPECIALIST_BUDGET_POLICY_VERSION = "dense-tiny-glm450-budget-v1"


def _priority(page: dict[str, Any]) -> float:
    raster = page.get("raster_features")
    raster = raster if isinstance(raster, dict) else {}
    ink = float(raster.get("ink_ratio") or 0)
    components = float(raster.get("components_per_megapixel") or 0)
    active_rows = float(raster.get("active_row_ratio") or 0)
    return ink + min(1.0, components / 8000) + active_rows


def schedule_dense_tiny_glm450(
    pages: list[dict[str, Any]],
    *,
    hard_seconds_per_page: float = 18.0,
    reserve_ratio: float = 0.10,
    baseline_seconds_per_page: float = 4.0,
    specialist_seconds_per_page: float = 27.44394349999493 * 1.10,
    maximum_specialist_share: float = 0.40,
) -> dict[str, Any]:
    page_count = len(pages)
    hard_budget = page_count * hard_seconds_per_page
    reserve = hard_budget * reserve_ratio
    baseline = page_count * baseline_seconds_per_page
    available = max(0.0, hard_budget - reserve - baseline)
    time_capacity = math.floor(available / specialist_seconds_per_page)
    share_capacity = math.floor(page_count * maximum_specialist_share)
    capacity = max(0, min(time_capacity, share_capacity))
    candidates = [
        {
            "page": int(page.get("page") or 0),
            "priority": _priority(page),
            "raster_features": page.get("raster_features", {}),
        }
        for page in pages
        if int(page.get("page") or 0) > 0
        and bool(page.get("risks", {}).get("dense_tiny_raster"))
    ]
    candidates.sort(key=lambda item: (-item["priority"], item["page"]))
    selected = candidates[:capacity]
    selected_pages = sorted(item["page"] for item in selected)
    deferred_pages = sorted(item["page"] for item in candidates[capacity:])
    conservative = baseline + reserve + len(selected) * specialist_seconds_per_page
    return {
        "policy_version": SPECIALIST_BUDGET_POLICY_VERSION,
        "page_count": page_count,
        "candidate_pages": [item["page"] for item in candidates],
        "selected_pages": selected_pages,
        "deferred_pages": deferred_pages,
        "capacity": capacity,
        "time_capacity": time_capacity,
        "share_capacity": share_capacity,
        "maximum_specialist_share": maximum_specialist_share,
        "budget": {
            "hard_seconds": hard_budget,
            "reserve_seconds": reserve,
            "baseline_seconds": baseline,
            "specialist_seconds_per_page": specialist_seconds_per_page,
            "conservative_seconds": conservative,
            "within_budget": conservative <= hard_budget,
        },
        "ranking": candidates,
        "gold_used": False,
        "claim_boundary": (
            "The schedule caps GLM pages using a fixed local cost model and Gold-free raster "
            "features. Deferred pages remain in the Paddle result. The cost model must be "
            "verified by an actual 100-page cold-start run before promotion."
        ),
    }
