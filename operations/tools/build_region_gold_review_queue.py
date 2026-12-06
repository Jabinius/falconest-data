from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLD = ROOT / "benchmarks/external/omnidocbench-v1.7/dev-70.json"
DEFAULT_FAILURES = (
    ROOT
    / "benchmarks/reports/omnidocbench-dev-mineru-3.4.4-official-failure-analysis-20260803.json"
)
DEFAULT_OUTPUT = (
    ROOT / "benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"
)
DEFAULT_ASSETS = ROOT / "benchmarks/gold-candidates/region-gold-assets-20260803"
IMAGE_PAGE_IDS = [
    "PPT_linear-algebra primer_page_007",
    "color_textbook_教材全解1+1二年级上册英语上海牛津版_page_067",
    "magazine_TheEconomist.2024.03.02_page_028",
    "newspaper_Chicago Tribune_0801@magazinesclubnew_page_032",
    "page-a70b2ec9-379a-4e83-9f64-852c343ec8cd",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def page_id(page: dict[str, Any]) -> str:
    return Path(str(page["page_info"]["image_path"])).stem


def clean_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def bbox(det: dict[str, Any]) -> list[float]:
    poly = [float(value) for value in det["poly"]]
    return [min(poly[0::2]), min(poly[1::2]), max(poly[0::2]), max(poly[1::2])]


def area(det: dict[str, Any]) -> float:
    left, top, right, bottom = bbox(det)
    return max(0.0, right - left) * max(0.0, bottom - top)


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-")
    return cleaned[:80] or hashlib.sha1(value.encode("utf-8")).hexdigest()[:16]


def save_visual(
    source: Path,
    output: Path,
    page_width: float,
    page_height: float,
    region: list[float] | None = None,
) -> None:
    with Image.open(source) as image:
        image = image.convert("RGB")
        if region:
            sx = image.width / page_width
            sy = image.height / page_height
            left, top, right, bottom = region
            pad = max(8, int(min(image.width, image.height) * 0.01))
            pixel_box = (
                max(0, int(left * sx) - pad),
                max(0, int(top * sy) - pad),
                min(image.width, int(right * sx) + pad),
                min(image.height, int(bottom * sy) + pad),
            )
            image = image.crop(pixel_box)
        if image.width > 1600:
            height = max(1, round(image.height * 1600 / image.width))
            image = image.resize((1600, height), Image.Resampling.LANCZOS)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output, "JPEG", quality=92, optimize=True)


def visual_asset(
    page: dict[str, Any],
    assets: Path,
    name: str,
    region: list[float] | None,
) -> dict[str, str]:
    info = page["page_info"]
    source = ROOT / "benchmarks/external/omnidocbench-v1.7/images" / info["image_path"]
    output = assets / f"{safe_name(name)}.jpg"
    save_visual(
        source,
        output,
        float(info["width"]),
        float(info["height"]),
        region,
    )
    return {
        "path": relative(output),
        "sha256": sha256_file(output),
        "source_image": relative(source),
        "source_image_sha256": sha256_file(source),
    }


def ordered_reference(page: dict[str, Any]) -> list[dict[str, Any]]:
    excluded = {
        "header",
        "footer",
        "page_number",
        "abandon",
        "text_mask",
        "table_mask",
        "chart_mask",
    }
    values = []
    for det in page["layout_dets"]:
        if det.get("ignore") or det.get("category_type") in excluded:
            continue
        raw = str(det.get("text") or det.get("html") or "")
        values.append(
            {
                "anno_id": str(det["anno_id"]),
                "order": det.get("order"),
                "category": det["category_type"],
                "preview": clean_html(raw)[:160],
            }
        )
    return sorted(values, key=lambda item: (item["order"] is None, item["order"] or 0))


def build(gold_path: Path, failure_path: Path, assets: Path) -> dict[str, Any]:
    pages = json.loads(gold_path.read_text(encoding="utf-8"))
    failures = json.loads(failure_path.read_text(encoding="utf-8"))
    by_id = {page_id(page): page for page in pages}
    failure_by_id = {str(page["id"]): page for page in failures["pages"]}

    table_ids = [
        item["id"]
        for item in sorted(
            (
                page
                for page in failures["pages"]
                if page["metrics"].get("table_teds") is not None
            ),
            key=lambda page: float(page["metrics"]["table_teds"]),
        )[:5]
    ]
    order_ids = [
        item["id"]
        for item in sorted(
            failures["pages"],
            key=lambda page: float(page["metrics"].get("reading_order_edit_distance") or 0),
            reverse=True,
        )[:5]
    ]

    items: list[dict[str, Any]] = []
    for item_id in table_ids:
        page = by_id[item_id]
        table = max(
            (det for det in page["layout_dets"] if det["category_type"] == "table"),
            key=area,
        )
        visual = visual_asset(page, assets, f"table-{item_id}-{table['anno_id']}", bbox(table))
        items.append(
            {
                "id": f"table-{item_id}-{table['anno_id']}",
                "axis": "table",
                "page_id": item_id,
                "attributes": page["page_info"]["page_attribute"],
                "visual": visual,
                "reference_candidate": {
                    "source": "OmniDocBench dev public annotation; requires visual audit",
                    "html": table["html"],
                },
                "selection_evidence": {
                    "mineru_table_teds": failure_by_id[item_id]["metrics"]["table_teds"],
                    "posthoc_development_selection": True,
                },
            }
        )

    for item_id in order_ids:
        page = by_id[item_id]
        visual = visual_asset(page, assets, f"order-{item_id}", None)
        sequence = ordered_reference(page)
        items.append(
            {
                "id": f"order-{item_id}",
                "axis": "reading_order",
                "page_id": item_id,
                "attributes": page["page_info"]["page_attribute"],
                "visual": visual,
                "reference_candidate": {
                    "source": "OmniDocBench dev public annotation; requires visual audit",
                    "anno_id_sequence": [item["anno_id"] for item in sequence],
                    "elements": sequence,
                },
                "selection_evidence": {
                    "mineru_reading_order_edit_distance": failure_by_id[item_id]["metrics"][
                        "reading_order_edit_distance"
                    ],
                    "posthoc_development_selection": True,
                },
            }
        )

    for item_id in IMAGE_PAGE_IDS:
        page = by_id[item_id]
        figure = max(
            (det for det in page["layout_dets"] if det["category_type"] == "figure"),
            key=area,
        )
        visual = visual_asset(page, assets, f"image-{item_id}-{figure['anno_id']}", bbox(figure))
        captions = [
            str(det.get("text") or "").strip()
            for det in page["layout_dets"]
            if det["category_type"] in {"figure_caption", "figure_footnote"}
            and str(det.get("text") or "").strip()
        ]
        items.append(
            {
                "id": f"image-{item_id}-{figure['anno_id']}",
                "axis": "image_semantics",
                "page_id": item_id,
                "attributes": page["page_info"]["page_attribute"],
                "visual": visual,
                "reference_candidate": {
                    "source": "Adjacent public annotations only; not image-description Gold",
                    "captions": captions,
                },
                "selection_evidence": {
                    "selection": "curated development diversity",
                    "posthoc_development_selection": True,
                },
            }
        )

    counts = {axis: sum(item["axis"] == axis for item in items) for axis in {
        "table", "reading_order", "image_semantics"
    }}
    return {
        "schema_version": "1.0",
        "status": "AWAITING_INDEPENDENT_HUMAN_REVIEW",
        "benchmark": "opendatalab/OmniDocBench v1.7 development split",
        "source_annotation": relative(gold_path),
        "source_annotation_sha256": sha256_file(gold_path),
        "failure_analysis": relative(failure_path),
        "failure_analysis_sha256": sha256_file(failure_path),
        "selection": "Post-hoc development failures plus curated figure diversity",
        "holdout": False,
        "human_verified": False,
        "score_eligible": False,
        "item_count": len(items),
        "axis_counts": counts,
        "items": items,
        "claim_boundary": (
            "These are development review candidates, not new Gold and not a holdout. "
            "Public table/order annotations are shown only after an independent draft. "
            "Image captions are context, not semantic descriptions. No item is scoreable "
            "until two distinct reviewers agree or a separate adjudicator resolves it."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build strict region Gold review candidates.")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--failures", type=Path, default=DEFAULT_FAILURES)
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = build(args.gold.resolve(), args.failures.resolve(), args.assets.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "items": result["item_count"], "axis_counts": result["axis_counts"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
