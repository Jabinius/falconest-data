from __future__ import annotations

import re
import statistics
from math import ceil
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from pipeline.normalize.pdf_object_layer import extract_pdf_object_layer


FORMULA_GLYPHS = set("∑∏∫√≤≥≈≠±×÷∞∂∇αβγδθλμρστφψω∈∉⊂⊆∪∩→↔")
NUMBER_RE = re.compile(r"\d(?:[\d.,:%+-]*\d)?")
RISK_POLICY_VERSION = "pdf-region-risk-v1"


def is_dense_tiny_raster(
    *,
    missing_text_layer: bool,
    ink_ratio: float,
    components_per_megapixel: float,
    active_row_ratio: float,
) -> bool:
    return bool(
        missing_text_layer
        and ink_ratio >= 0.30
        and (components_per_megapixel >= 4000 or active_row_ratio >= 0.98)
    )


def _raster_density_features(path: Path, *, dpi: int = 144) -> list[dict[str, Any]]:
    import pypdfium2 as pdfium
    from PIL import Image

    document = pdfium.PdfDocument(str(path))
    results: list[dict[str, Any]] = []
    try:
        for index in range(len(document)):
            page = document[index]
            try:
                image = page.render(scale=dpi / 72, rev_byteorder=True).to_pil().convert("L")
            finally:
                page.close()
            histogram = image.histogram()
            total = max(1, image.width * image.height)
            ink_ratio = sum(histogram[:210]) / total
            dark_ratio = sum(histogram[:128]) / total
            target_width = min(400, image.width)
            target_height = max(1, round(image.height * target_width / image.width))
            reduced = image.resize((target_width, target_height), Image.Resampling.LANCZOS)
            mask = bytes(1 if value < 205 else 0 for value in reduced.tobytes())
            visited = bytearray(len(mask))
            component_heights: list[int] = []
            component_widths: list[int] = []
            component_areas: list[int] = []
            for offset, value in enumerate(mask):
                if not value or visited[offset]:
                    continue
                stack = [offset]
                visited[offset] = 1
                min_x = max_x = offset % target_width
                min_y = max_y = offset // target_width
                area = 0
                while stack:
                    current = stack.pop()
                    x = current % target_width
                    y = current // target_width
                    area += 1
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    min_y, max_y = min(min_y, y), max(max_y, y)
                    for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                        if nx < 0 or nx >= target_width or ny < 0 or ny >= target_height:
                            continue
                        neighbor = ny * target_width + nx
                        if mask[neighbor] and not visited[neighbor]:
                            visited[neighbor] = 1
                            stack.append(neighbor)
                if area >= 2:
                    component_areas.append(area)
                    component_widths.append(max_x - min_x + 1)
                    component_heights.append(max_y - min_y + 1)
            active_rows = 0
            row_threshold = max(1, round(target_width * 0.01))
            for y in range(target_height):
                start = y * target_width
                if sum(mask[start : start + target_width]) >= row_threshold:
                    active_rows += 1
            megapixels = max(0.001, target_width * target_height / 1_000_000)
            results.append(
                {
                    "dpi": dpi,
                    "render_width": image.width,
                    "render_height": image.height,
                    "ink_ratio": ink_ratio,
                    "dark_ratio": dark_ratio,
                    "analysis_width": target_width,
                    "analysis_height": target_height,
                    "component_count": len(component_areas),
                    "components_per_megapixel": len(component_areas) / megapixels,
                    "median_component_height": statistics.median(component_heights) if component_heights else None,
                    "median_component_width": statistics.median(component_widths) if component_widths else None,
                    "median_component_area": statistics.median(component_areas) if component_areas else None,
                    "active_row_ratio": active_rows / max(1, target_height),
                }
            )
    finally:
        document.close()
    return results


def _bbox_union(items: list[list[float]]) -> list[float] | None:
    if not items:
        return None
    return [
        min(item[0] for item in items),
        min(item[1] for item in items),
        max(item[2] for item in items),
        max(item[3] for item in items),
    ]


def _row_clusters(objects: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group PDF text objects into visual rows without using extracted reading order."""
    ordered = sorted(
        objects,
        key=lambda item: (
            (float(item["bbox"][1]) + float(item["bbox"][3])) / 2,
            float(item["bbox"][0]),
        ),
    )
    rows: list[list[dict[str, Any]]] = []
    centers: list[float] = []
    for item in ordered:
        center = (float(item["bbox"][1]) + float(item["bbox"][3])) / 2
        height = max(1.0, float(item["bbox"][3]) - float(item["bbox"][1]))
        best: int | None = None
        best_distance = float("inf")
        for index, row_center in enumerate(centers):
            distance = abs(center - row_center)
            if distance <= max(3.0, height * 0.55) and distance < best_distance:
                best = index
                best_distance = distance
        if best is None:
            rows.append([item])
            centers.append(center)
        else:
            rows[best].append(item)
            centers[best] = sum(
                (float(value["bbox"][1]) + float(value["bbox"][3])) / 2
                for value in rows[best]
            ) / len(rows[best])
    return rows


def _merged_intervals(
    row: list[dict[str, Any]], *, maximum_gap: float
) -> list[list[float]]:
    intervals = sorted(
        ([float(item["bbox"][0]), float(item["bbox"][2])] for item in row),
        key=lambda value: value[0],
    )
    merged: list[list[float]] = []
    for left, right in intervals:
        if not merged or left - merged[-1][1] > maximum_gap:
            merged.append([left, right])
        else:
            merged[-1][1] = max(merged[-1][1], right)
    return merged


def _column_signal(objects: list[dict[str, Any]], width: float) -> dict[str, Any]:
    usable = [
        item
        for item in objects
        if len(str(item.get("text") or "").strip()) >= 2
        and not item.get("visibility_candidate")
    ]
    rows = _row_clusters(usable)
    split_rows = 0
    gutter_widths: list[float] = []
    for row in rows:
        intervals = _merged_intervals(row, maximum_gap=max(8.0, width * 0.015))
        pairs = [
            (left, right)
            for left in intervals
            for right in intervals
            if left[1] <= width * 0.49
            and right[0] >= width * 0.51
            and left[1] - left[0] >= width * 0.12
            and right[1] - right[0] >= width * 0.12
            and right[0] - left[1] >= width * 0.04
        ]
        if pairs:
            split_rows += 1
            gutter_widths.append(max(right[0] - left[1] for left, right in pairs))
    minimum_split_rows = max(3, ceil(len(rows) * 0.18))
    detected = bool(rows) and split_rows >= minimum_split_rows
    left = [item for item in usable if float(item["bbox"][2]) <= width * 0.49]
    right = [item for item in usable if float(item["bbox"][0]) >= width * 0.51]
    return {
        "detected": detected,
        "left_objects": len(left),
        "right_objects": len(right),
        "row_count": len(rows),
        "split_rows": split_rows,
        "split_row_ratio": split_rows / max(1, len(rows)),
        "minimum_split_rows": minimum_split_rows,
        "median_gutter_width": statistics.median(gutter_widths) if gutter_widths else None,
        "regions": [
            {"role": "left-column-candidate", "bbox": _bbox_union([item["bbox"] for item in left])},
            {"role": "right-column-candidate", "bbox": _bbox_union([item["bbox"] for item in right])},
        ]
        if detected
        else [],
    }


def _cluster_region_candidates(
    items: list[dict[str, Any]],
    *,
    role: str,
    page_width: float,
    page_height: float,
) -> list[dict[str, Any]]:
    """Create compact source regions instead of one page-spanning union box."""
    clusters: list[list[dict[str, Any]]] = []
    for item in sorted(items, key=lambda value: (float(value["bbox"][1]), float(value["bbox"][0]))):
        bbox = [float(value) for value in item["bbox"]]
        selected: list[dict[str, Any]] | None = None
        for cluster in clusters:
            union = _bbox_union([value["bbox"] for value in cluster])
            if union is None:
                continue
            vertical_gap = max(0.0, union[1] - bbox[3], bbox[1] - union[3])
            horizontal_gap = max(0.0, union[0] - bbox[2], bbox[0] - union[2])
            horizontal_overlap = min(union[2], bbox[2]) - max(union[0], bbox[0])
            if vertical_gap <= 12.0 and (
                horizontal_overlap >= 0 or horizontal_gap <= page_width * 0.06
            ):
                selected = cluster
                break
        if selected is None:
            clusters.append([item])
        else:
            selected.append(item)
    results: list[dict[str, Any]] = []
    for index, cluster in enumerate(clusters, 1):
        union = _bbox_union([value["bbox"] for value in cluster])
        if union is None:
            continue
        padding = 4.0
        bbox = [
            max(0.0, union[0] - padding),
            max(0.0, union[1] - padding),
            min(page_width, union[2] + padding),
            min(page_height, union[3] + padding),
        ]
        area_ratio = (
            max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])
            / max(1.0, page_width * page_height)
        )
        results.append(
            {
                "role": role,
                "region_index": index,
                "bbox": bbox,
                "object_count": len(cluster),
                "area_ratio": area_ratio,
            }
        )
    return results


def analyze_page(page: dict[str, Any], *, pypdf_text_characters: int | None = None) -> dict[str, Any]:
    objects = [item for item in page.get("text_objects", []) if isinstance(item, dict)]
    visible = [item for item in objects if not item.get("visibility_candidate")]
    text = " ".join(str(item.get("text") or "") for item in visible)
    compact = "".join(text.split())
    sizes = [float(item.get("font_size") or 0) for item in visible if float(item.get("font_size") or 0) > 0]
    small = [item for item in visible if 0 < float(item.get("font_size") or 0) <= 6.0]
    formula = [
        item
        for item in visible
        if any(char in FORMULA_GLYPHS for char in str(item.get("text") or ""))
        or any(style in {"superscript", "subscript"} for style in item.get("styles", []))
    ]
    formula_chars = sum(len(str(item.get("text") or "")) for item in formula)
    numeric_chars = sum(len(match.group(0)) for match in NUMBER_RE.finditer(compact))
    lines = [line for line in page.get("horizontal_lines", []) if isinstance(line, list)]
    columns = _column_signal(visible, float(page.get("width") or 0))
    small_ratio = sum(len(str(item.get("text") or "")) for item in small) / max(1, len(compact))
    formula_ratio = formula_chars / max(1, len(compact))
    numeric_ratio = numeric_chars / max(1, len(compact))
    pdfium_characters = len(compact)
    extractor_disagreement = bool(
        pypdf_text_characters is not None
        and (
            (pdfium_characters < 20 <= pypdf_text_characters)
            or (pypdf_text_characters < 20 <= pdfium_characters)
            or max(pdfium_characters, pypdf_text_characters)
            >= 4 * max(1, min(pdfium_characters, pypdf_text_characters))
        )
    )
    risks = {
        "scan_or_missing_text_layer": len(compact) < 20,
        "tiny_text": bool(sizes) and (statistics.median(sizes) <= 7.0 or small_ratio >= 0.2),
        "table_structure": len(lines) >= 3 and numeric_ratio >= 0.05,
        "multi_column_order": bool(columns["detected"]),
        "formula_structure": len(formula) >= 2 or formula_ratio >= 0.015,
        "hidden_or_nonvisible_text": any(item.get("visibility_candidate") for item in objects),
        "text_extractor_disagreement": extractor_disagreement,
    }
    specialist_map = {
        "scan_or_missing_text_layer": "ocr",
        "tiny_text": "high-dpi-text-ocr",
        "table_structure": "table-topology",
        "multi_column_order": "layout-reading-order",
        "formula_structure": "formula-recognition",
        "hidden_or_nonvisible_text": "pdf-object-visibility-audit",
        "text_extractor_disagreement": "dual-extractor-layout-audit",
    }
    specialists = [specialist for risk, specialist in specialist_map.items() if risks[risk]]
    regions = []
    for role, selected in (("tiny-text-candidate", small), ("formula-candidate", formula)):
        regions.extend(
            _cluster_region_candidates(
                selected,
                role=role,
                page_width=float(page.get("width") or 0),
                page_height=float(page.get("height") or 0),
            )
        )
    if risks["table_structure"]:
        regions.append({"role": "table-line-envelope", "bbox": _bbox_union(lines), "line_count": len(lines)})
    regions.extend(columns["regions"])
    return {
        "page": int(page.get("page") or 0),
        "width": float(page.get("width") or 0),
        "height": float(page.get("height") or 0),
        "features": {
            "visible_text_characters": len(compact),
            "pypdf_text_characters": pypdf_text_characters,
            "text_objects": len(visible),
            "median_font_size": statistics.median(sizes) if sizes else None,
            "small_text_character_ratio": small_ratio,
            "formula_character_ratio": formula_ratio,
            "numeric_character_ratio": numeric_ratio,
            "horizontal_lines": len(lines),
            "visibility_candidates": sum(bool(item.get("visibility_candidate")) for item in objects),
            "column_signal": columns,
        },
        "risks": risks,
        "specialists": specialists,
        "candidate_regions": regions,
        "gold_used": False,
    }


def analyze_pdf(path: Path) -> dict[str, Any]:
    layer = extract_pdf_object_layer(path)
    reader = PdfReader(str(path))
    pypdf_counts = [len("".join((page.extract_text() or "").split())) for page in reader.pages]
    raster_features = _raster_density_features(path)
    pages = []
    for index, page in enumerate(layer.get("pages", [])):
        analyzed = analyze_page(
            page,
            pypdf_text_characters=pypdf_counts[index]
            if index < len(pypdf_counts)
            else None,
        )
        raster = raster_features[index] if index < len(raster_features) else {}
        dense_tiny = is_dense_tiny_raster(
            missing_text_layer=bool(
                analyzed["risks"].get("scan_or_missing_text_layer")
            ),
            ink_ratio=float(raster.get("ink_ratio") or 0),
            components_per_megapixel=float(
                raster.get("components_per_megapixel") or 0
            ),
            active_row_ratio=float(raster.get("active_row_ratio") or 0),
        )
        analyzed["raster_features"] = raster
        analyzed["risks"]["dense_tiny_raster"] = dense_tiny
        if dense_tiny:
            analyzed["specialists"].append("high-dpi-tiny-text-ocr")
        pages.append(analyzed)
    risk_names = (
        "scan_or_missing_text_layer",
        "tiny_text",
        "table_structure",
        "multi_column_order",
        "formula_structure",
        "hidden_or_nonvisible_text",
        "text_extractor_disagreement",
        "dense_tiny_raster",
    )
    return {
        "source": str(path),
        "policy_version": RISK_POLICY_VERSION,
        "object_layer_status": layer.get("status"),
        "pages": pages,
        "risk_page_counts": {name: sum(bool(page["risks"].get(name)) for page in pages) for name in risk_names},
        "gold_used": False,
    }
