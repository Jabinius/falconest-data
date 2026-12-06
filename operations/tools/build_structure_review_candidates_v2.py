#!/usr/bin/env python3
"""Build diverse table and reading-order review candidates without predictions.

Selection uses only public development annotations' element categories, geometry,
and coarse page attributes. It never reads a framework result, failure score,
table TEDS, reading-order distance, or model prediction.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from operations.tools.build_region_gold_review_queue import (
    ROOT,
    area,
    bbox,
    ordered_reference,
    page_id,
    relative,
    sha256_file,
    visual_asset,
)


DEFAULT_SOURCE = ROOT / "benchmarks/external/omnidocbench-v1.7/dev-70.json"
DEFAULT_ASSETS = ROOT / "benchmarks/gold-candidates/structure-assets-40-20260805"
DEFAULT_OUTPUT = ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json"


def attributes(page: dict[str, Any]) -> dict[str, Any]:
    return dict(page["page_info"].get("page_attribute") or {})


def feature_values(page: dict[str, Any], include_categories: bool) -> set[str]:
    attrs = attributes(page)
    values = {
        f"data_source={attrs.get('data_source', 'unknown')}",
        f"language={attrs.get('language', 'unknown')}",
        f"layout={attrs.get('layout', 'unknown')}",
    }
    values.update(f"special_issue={value}" for value in attrs.get("special_issue", []))
    if include_categories:
        values.update(
            f"category={det.get('category_type')}"
            for det in page.get("layout_dets", [])
            if not det.get("ignore")
        )
    return values


def diverse_select(
    pages: list[dict[str, Any]], count: int, include_categories: bool
) -> list[dict[str, Any]]:
    remaining = sorted(pages, key=page_id)
    selected: list[dict[str, Any]] = []
    covered: set[str] = set()
    while remaining and len(selected) < count:
        ranked = []
        for page in remaining:
            features = feature_values(page, include_categories)
            new = features - covered
            core_new = sum(
                value.startswith(("data_source=", "language=", "layout="))
                for value in new
            )
            issue_new = sum(value.startswith("special_issue=") for value in new)
            category_new = sum(value.startswith("category=") for value in new)
            content_elements = sum(not det.get("ignore") for det in page.get("layout_dets", []))
            score = (core_new * 100) + (issue_new * 10) + category_new
            ranked.append((score, content_elements, page_id(page), page, features))
        _, _, _, winner, winner_features = max(
            ranked, key=lambda value: (value[0], value[1], value[2])
        )
        selected.append(winner)
        covered.update(winner_features)
        remaining.remove(winner)
    if len(selected) != count:
        raise ValueError(f"expected {count} diverse pages, found {len(selected)}")
    return selected


def coverage(items: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for key in ("data_source", "language", "layout"):
        counts: dict[str, int] = {}
        for item in items:
            value = str(item["attributes"].get(key) or "unknown")
            counts[value] = counts.get(value, 0) + 1
        result[key] = dict(sorted(counts.items()))
    return result


def build(source_path: Path, assets: Path, per_axis: int = 20) -> dict[str, Any]:
    pages = json.loads(source_path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(pages, list):
        raise TypeError("source annotation must be a page list")
    table_pages = [
        page
        for page in pages
        if any(
            det.get("category_type") == "table" and not det.get("ignore")
            for det in page.get("layout_dets", [])
        )
    ]
    order_pages = [
        page
        for page in pages
        if len(ordered_reference(page)) >= 6
    ]
    selected_tables = diverse_select(table_pages, per_axis, include_categories=False)
    selected_orders = diverse_select(order_pages, per_axis, include_categories=True)

    items: list[dict[str, Any]] = []
    for page in selected_tables:
        pid = page_id(page)
        table = max(
            (
                det
                for det in page["layout_dets"]
                if det.get("category_type") == "table" and not det.get("ignore")
            ),
            key=area,
        )
        item_id = f"table-{pid}-{table['anno_id']}"
        items.append(
            {
                "id": item_id,
                "axis": "table",
                "page_id": pid,
                "attributes": attributes(page),
                "visual": visual_asset(page, assets, item_id, bbox(table)),
                "reference_candidate": {
                    "source": "OmniDocBench public development annotation; reveal only after independent draft",
                    "html": table.get("html", ""),
                },
                "selection_evidence": {
                    "rule": "greedy coarse-attribute diversity; largest table geometry per selected page",
                    "uses_model_prediction": False,
                    "uses_failure_score": False,
                    "uses_table_teds": False,
                    "uses_reference_html_for_selection": False,
                },
            }
        )
    for page in selected_orders:
        pid = page_id(page)
        item_id = f"order-{pid}"
        sequence = ordered_reference(page)
        items.append(
            {
                "id": item_id,
                "axis": "reading_order",
                "page_id": pid,
                "attributes": attributes(page),
                "visual": visual_asset(page, assets, item_id, None),
                "reference_candidate": {
                    "source": "OmniDocBench public development annotation; reveal only after independent draft",
                    "anno_id_sequence": [item["anno_id"] for item in sequence],
                    "elements": sequence,
                },
                "selection_evidence": {
                    "rule": "greedy coarse-attribute/category diversity among pages with at least six content elements",
                    "uses_model_prediction": False,
                    "uses_failure_score": False,
                    "uses_reading_order_distance": False,
                    "uses_reference_order_for_selection": False,
                },
            }
        )

    axis_counts = {
        axis: sum(item["axis"] == axis for item in items)
        for axis in ("table", "reading_order")
    }
    return {
        "schema_version": "2.0",
        "status": "AWAITING_INDEPENDENT_HUMAN_REVIEW",
        "benchmark": "opendatalab/OmniDocBench v1.7 development split",
        "source_annotation": relative(source_path),
        "source_annotation_sha256": sha256_file(source_path),
        "selection": (
            "Prediction-blind and failure-score-blind greedy diversity over coarse page "
            "attributes, element categories, and geometry."
        ),
        "holdout": False,
        "human_verified": False,
        "score_eligible": False,
        "item_count": len(items),
        "axis_counts": axis_counts,
        "attribute_coverage": coverage(items),
        "items": items,
        "claim_boundary": (
            "These 40 items expand development review breadth only. Public table/order "
            "references remain hidden until an independent draft. They are not Gold, not "
            "holdout, and not scoreable before two-reviewer agreement or adjudication."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--per-axis", type=int, default=20)
    args = parser.parse_args()
    report = build(args.source.resolve(), args.assets.resolve(), args.per_axis)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"items": report["item_count"], "axis_counts": report["axis_counts"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
