"""Plan additional public PDF pages without treating them as evaluated evidence.

The repository intentionally keeps the OmniDocBench 70-page development split
and 50-page frozen holdout separate.  This planner reads the full public
annotation metadata, excludes every page in the local 120-page selection, and
emits a deterministic download/conversion queue for the remaining public pages.
It never downloads files, changes a score, or promotes a candidate to Gold.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.parse
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256_json(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def page_features(page: dict[str, Any]) -> set[str]:
    info = page.get("page_info") or {}
    attrs = info.get("page_attribute") or {}
    features = {f"language:{attrs.get('language')}"}
    features.add(f"layout:{attrs.get('layout')}")
    for issue in attrs.get("special_issue") or []:
        features.add(f"special:{issue}")
    categories = {
        str(item.get("category_type"))
        for item in page.get("layout_dets") or []
        if isinstance(item, dict) and item.get("ignore") is not True
    }
    if categories & {
        "equation_isolated",
        "equation_semantic",
        "equation_caption",
        "equation_explanation",
    }:
        features.add("content:formula")
    if "table" in categories:
        features.add("content:table")
    if "figure" in categories:
        features.add("content:figure")
    return features


def page_record(
    page: dict[str, Any], *, root: Path, local_ids: set[str]
) -> dict[str, Any]:
    info = page.get("page_info") or {}
    attrs = info.get("page_attribute") or {}
    image_path = str(info.get("image_path") or "")
    image_file = root / "benchmarks" / "external" / "omnidocbench-v1.7" / "images" / Path(image_path).name
    features = sorted(page_features(page))
    return {
        "id": str(page.get("page_info", {}).get("sample_id") or image_path),
        "image_path": image_path,
        "image_filename": Path(image_path).name,
        "image_local": image_file.is_file(),
        "image_bytes": image_file.stat().st_size if image_file.is_file() else None,
        "source_index": page.get("page_info", {}).get("sample_id"),
        "page_no": page.get("page_info", {}).get("page_no"),
        "width": info.get("width"),
        "height": info.get("height"),
        "language": attrs.get("language"),
        "layout": attrs.get("layout"),
        "data_source": attrs.get("data_source"),
        "features": features,
        "already_in_local_120": Path(image_path).name in local_ids,
        "download_url": (
            "https://huggingface.co/datasets/opendatalab/OmniDocBench/resolve/main/"
            + urllib.parse.quote("images/" + image_path, safe="/")
        ),
        "status": "DOWNLOAD_AND_WRAP_REQUIRED",
        "score_eligible": False,
    }


def choose_candidates(
    records: list[dict[str, Any]],
    *,
    feature: str,
    count: int,
    already_selected: set[str],
) -> list[dict[str, Any]]:
    pool = [
        item
        for item in records
        if feature in item["features"] and item["image_path"] not in already_selected
    ]
    # Prefer different source/layout pairs, then stable annotation order.  The
    # choice is a coverage plan, not an accuracy result.
    pool.sort(
        key=lambda item: (
            item.get("data_source") or "",
            item.get("layout") or "",
            item.get("image_path") or "",
        )
    )
    selected: list[dict[str, Any]] = []
    seen_pairs: set[tuple[Any, Any]] = set()
    # First pass maximises source/layout diversity.  A second pass fills the
    # quota when the remaining pages necessarily share those pairs.
    for item in pool:
        pair = (item.get("data_source"), item.get("layout"))
        if pair in seen_pairs:
            continue
        selected.append(item)
        already_selected.add(item["image_path"])
        seen_pairs.add(pair)
        if len(selected) >= count:
            return selected
    for item in pool:
        if item["image_path"] in already_selected:
            continue
        selected.append(item)
        already_selected.add(item["image_path"])
        if len(selected) >= count:
            break
    return selected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    external = root / "benchmarks" / "external" / "omnidocbench-v1.7"
    full = read_json(external / "OmniDocBench.json")
    selection = read_json(external / "subset-120.json")
    if not isinstance(full, list) or not isinstance(selection, dict):
        raise TypeError("unexpected OmniDocBench metadata shape")
    selected_items = selection.get("items") or []
    local_ids = {
        Path(str(item.get("image_path") or "")).name
        for item in selected_items
        if isinstance(item, dict)
    }
    full_by_path = {
        str(item.get("page_info", {}).get("image_path") or ""): item
        for item in full
        if isinstance(item, dict)
    }
    records = [
        page_record(page, root=root, local_ids=local_ids)
        for image_path, page in full_by_path.items()
        if image_path and Path(image_path).name not in local_ids
    ]
    reserved: set[str] = set()
    queues = {
        "mixed_script": choose_candidates(
            records, feature="language:en_ch_mixed", count=13, already_selected=reserved
        ),
        "traditional_chinese": choose_candidates(
            records,
            feature="language:traditional_chinese",
            count=7,
            already_selected=reserved,
        ),
        "math_pages": choose_candidates(
            records, feature="content:formula", count=5, already_selected=reserved
        ),
    }
    selected_queue = [
        {"axis": axis, **item}
        for axis, items in queues.items()
        for item in items
    ]
    synthetic_manifest = root / "benchmarks" / "challenges" / "pdf-richtext-adversarial-v1.2" / "manifest.json"
    synthetic = read_json(synthetic_manifest) if synthetic_manifest.is_file() else {}
    synthetic_pages = [
        item
        for item in (synthetic.get("pages") or synthetic.get("items") or [])
        if isinstance(item, dict)
        and "cross_page_tables" in str(item).lower()
    ]
    counts = Counter(item["axis"] for item in selected_queue)
    result = {
        "schema_version": "falconest-public-sample-gap-acquisition-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "QUEUE_PLANNED_NO_DOWNLOAD",
        "source": {
            "dataset": "opendatalab/OmniDocBench",
            "metadata": "benchmarks/external/omnidocbench-v1.7/OmniDocBench.json",
            "local_selection": "benchmarks/external/omnidocbench-v1.7/subset-120.json",
            "local_selection_pages": len(selected_items),
            "excluded_local_selection_pages": len(local_ids),
            "full_public_metadata_pages": len(full),
            "metadata_sha256": sha256_json(full),
        },
        "requested_axes": {
            "mixed_script": {"requested": 13, "planned": counts["mixed_script"]},
            "traditional_chinese": {
                "requested": 7,
                "planned": counts["traditional_chinese"],
            },
            "math_pages": {"requested": 5, "planned": counts["math_pages"]},
            "cross_page_tables": {
                "requested": 4,
                "planned": 0,
                "reason": (
                    "OmniDocBench page annotations do not provide a public multi-page "
                    "table unit in this local metadata; use the v1.2 synthetic contract "
                    "for engineering only, then obtain a separate real public source."
                ),
            },
        },
        "public_page_queue": selected_queue,
        "synthetic_contract_queue": {
            "suite_id": "pdf-richtext-adversarial-v1.2",
            "cross_page_table_candidates_seen": len(synthetic_pages),
            "score_eligible": False,
            "status": "ENGINEERING_ONLY",
        },
        "next_steps": [
            "download only public_page_queue records and verify image SHA-256",
            "wrap each downloaded page into a one-page PDF with byte/pixel audit",
            "convert with every compared tool on the same frozen manifest",
            "score only after source Gold and holdout policy are frozen",
            "do not count synthetic cross-page contracts as public coverage",
        ],
        "claim_boundary": (
            "This is a deterministic acquisition queue, not a conversion result. "
            "Uncached pages, planned pages, and synthetic contracts are excluded "
            "from scores and cannot prove universal 100 percent fidelity."
        ),
    }
    output = (
        args.output.resolve()
        if args.output is not None
        else root / "benchmarks" / "reports" / "pdf-public-sample-gap-acquisition-20260807.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "queue": len(selected_queue),
                "axes": dict(counts),
                "output": str(output),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
