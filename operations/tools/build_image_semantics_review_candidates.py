from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = ROOT / "benchmarks/external/omnidocbench-v1.7/dev-70.json"
DEFAULT_IMAGES = ROOT / "benchmarks/external/omnidocbench-v1.7/images"
DEFAULT_ASSETS = ROOT / "benchmarks/gold-candidates/image-semantics-assets-20-20260804-v2"
DEFAULT_OUTPUT = ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json"
TARGET = 20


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


def bbox(det: dict[str, Any]) -> list[float]:
    poly = [float(value) for value in det["poly"]]
    return [min(poly[0::2]), min(poly[1::2]), max(poly[0::2]), max(poly[1::2])]


def area(det: dict[str, Any]) -> float:
    left, top, right, bottom = bbox(det)
    return max(0.0, right - left) * max(0.0, bottom - top)


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-")
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"{cleaned[:56] or 'asset'}-{digest}"


def save_crop(page: dict[str, Any], det: dict[str, Any], images: Path, assets: Path) -> dict[str, str]:
    info = page["page_info"]
    source = images / str(info["image_path"])
    item_id = f"image-{page_id(page)}-{det['anno_id']}"
    output = assets / f"{safe_name(item_id)}.jpg"
    region = bbox(det)
    with Image.open(source) as opened:
        image = opened.convert("RGB")
        sx = image.width / float(info["width"])
        sy = image.height / float(info["height"])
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
            new_height = max(1, round(image.height * 1600 / image.width))
            image = image.resize((1600, new_height), Image.Resampling.LANCZOS)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output, "JPEG", quality=92, optimize=True)
    return {
        "path": relative(output),
        "sha256": sha256_file(output),
        "source_image": relative(source),
        "source_image_sha256": sha256_file(source),
    }


def _figures(page: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        det
        for det in page["layout_dets"]
        if det.get("category_type") == "figure" and not det.get("ignore", False) and area(det) > 0
    ]


def select(pages: list[dict[str, Any]], target: int = TARGET) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    figure_pages = [page for page in pages if _figures(page)]
    if len(figure_pages) > target:
        raise ValueError("target is smaller than the number of figure-bearing pages")

    selected: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    leftovers: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for page in sorted(figure_pages, key=page_id):
        figures = sorted(_figures(page), key=lambda det: (-area(det), str(det["anno_id"])))
        selected.append((page, figures[0], "largest_figure_from_each_figure_bearing_page"))
        leftovers.extend((page, det) for det in figures[1:])

    needed = target - len(selected)
    # The supplement is selected by normalized box area and stable identifiers only.
    # Caption text, model predictions, failure scores, and review Gold are never read.
    leftovers.sort(
        key=lambda pair: (
            -(area(pair[1]) / (float(pair[0]["page_info"]["width"]) * float(pair[0]["page_info"]["height"]))),
            page_id(pair[0]),
            str(pair[1]["anno_id"]),
        )
    )
    if len(leftovers) < needed:
        raise ValueError(f"only {len(selected) + len(leftovers)} eligible figures; target={target}")
    selected.extend((page, det, "largest_remaining_normalized_geometry") for page, det in leftovers[:needed])
    return selected


def build(source: Path, images: Path, assets: Path, target: int = TARGET) -> dict[str, Any]:
    pages = json.loads(source.read_text(encoding="utf-8"))
    chosen = select(pages, target)
    items = []
    for page, det, selection_rule in chosen:
        info = page["page_info"]
        pid = page_id(page)
        item_id = f"image-{pid}-{det['anno_id']}"
        items.append(
            {
                "id": item_id,
                "axis": "image_semantics",
                "page_id": pid,
                "attributes": info["page_attribute"],
                "bbox": bbox(det),
                "normalized_area": round(
                    area(det) / (float(info["width"]) * float(info["height"])), 8
                ),
                "visual": save_crop(page, det, images, assets),
                "reference_candidate": {
                    "withheld": True,
                    "reason": "No caption, neighboring text, model output, or semantic answer is exposed before the independent draft.",
                },
                "selection_evidence": {
                    "rule": selection_rule,
                    "uses_semantic_reference": False,
                    "uses_model_prediction": False,
                    "uses_failure_score": False,
                },
            }
        )

    attributes = [item["attributes"] for item in items]
    return {
        "schema_version": "1.0",
        "status": "AWAITING_INDEPENDENT_HUMAN_REVIEW",
        "benchmark": "opendatalab/OmniDocBench v1.7 development split",
        "source_annotation": relative(source),
        "source_annotation_sha256": sha256_file(source),
        "selection": (
            "All 19 figure-bearing dev70 pages contribute their largest figure; one additional "
            "region is chosen by normalized geometry. Selection is label- and prediction-blind."
        ),
        "holdout": False,
        "human_verified": False,
        "score_eligible": False,
        "item_count": len(items),
        "unique_page_count": len({item["page_id"] for item in items}),
        "axis_counts": {"image_semantics": len(items)},
        "attribute_coverage": {
            "data_source": dict(sorted(Counter(value.get("data_source") for value in attributes).items())),
            "language": dict(sorted(Counter(value.get("language") for value in attributes).items())),
            "layout": dict(sorted(Counter(value.get("layout") for value in attributes).items())),
        },
        "items": items,
        "claim_boundary": (
            "These 20 items are non-scoreable development candidates, not Gold and not a holdout. "
            "Two distinct independent reviewers must agree after canonicalization, or a separate "
            "adjudicator must resolve the item, before it can enter any accuracy comparison."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build label-blind image-semantics review candidates.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--images", type=Path, default=DEFAULT_IMAGES)
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--target", type=int, default=TARGET)
    args = parser.parse_args()
    result = build(args.source.resolve(), args.images.resolve(), args.assets.resolve(), args.target)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "items": result["item_count"], "pages": result["unique_page_count"], "coverage": result["attribute_coverage"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
