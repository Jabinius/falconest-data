from __future__ import annotations

import json
import html
import re
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.adapters.native_pdf_object import render_pdf_facsimile


class RapidOCRAdapter(FrameworkAdapter):
    """CPU-only raster OCR adapter for scan-like or image-only PDF pages.

    RapidOCR is intentionally a text candidate path.  It does not infer table
    topology, formula LaTeX, image semantics, or reading-order correctness;
    those fields remain review-required in the normalized document.
    """

    def _runtime_paths(self) -> list[Path]:
        runtime = self.manifest.get("runtime") or {}
        values = [
            runtime.get("onnxruntime_site_packages"),
            runtime.get("rapidocr_site_packages"),
        ]
        result: list[Path] = []
        for value in values:
            if not value:
                continue
            path = (self.project_root / str(value)).resolve()
            if path.is_dir() and path not in result:
                result.append(path)
        return result

    def _load_engine(self) -> Any:
        for path in reversed(self._runtime_paths()):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        from rapidocr import RapidOCR  # type: ignore

        return RapidOCR()

    def doctor(self) -> dict[str, Any]:
        missing: list[str] = []
        versions: dict[str, str] = {}
        try:
            import pypdfium2

            versions["pypdfium2"] = str(pypdfium2.PYPDFIUM_INFO.version)
        except ImportError:
            missing.append("pypdfium2")
        runtime_paths = self._runtime_paths()
        if not runtime_paths:
            missing.append("rapidocr-runtime-paths")
        try:
            for path in reversed(runtime_paths):
                if str(path) not in sys.path:
                    sys.path.insert(0, str(path))
            import rapidocr  # type: ignore

            versions["rapidocr"] = str(getattr(rapidocr, "__version__", "unknown"))
        except ImportError:
            missing.append("rapidocr")
        try:
            import onnxruntime  # type: ignore

            versions["onnxruntime"] = str(getattr(onnxruntime, "__version__", "unknown"))
        except ImportError:
            missing.append("onnxruntime")
        return {
            "framework": "rapidocr",
            "version": self.version,
            "mode": self.manifest.get("default_mode", "cpu-raster-ocr"),
            "ok": not missing,
            "offline": True,
            "device": "cpu",
            "missing": missing,
            "runtime_paths": [str(path) for path in runtime_paths],
            "libraries": versions,
        }

    @staticmethod
    def _flatten_poly(box: Any) -> list[float]:
        values: list[float] = []
        for point in box:
            values.extend(float(value) for value in point)
        return values

    @staticmethod
    def _join_line_text(items: list[dict[str, Any]]) -> str:
        """Join a baseline while retaining a generic CJK/Latin boundary cue."""
        values: list[str] = []
        for item in items:
            value = str(item.get("block_content") or "").strip()
            if not value:
                continue
            if values:
                previous = values[-1]
                previous_cjk = any("\u3400" <= char <= "\u9fff" for char in previous)
                current_latin = any(char.isascii() and char.isalpha() for char in value)
                separator = (
                    " / "
                    if previous_cjk
                    and current_latin
                    and not previous.rstrip().endswith(("/", "／"))
                    and not value.lstrip().startswith(("/", "／"))
                    else " "
                )
                values.append(separator + value)
            else:
                values.append(value)
        return "".join(values)

    @staticmethod
    def _row_groups(detections: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        groups: list[list[dict[str, Any]]] = []
        baselines: list[float] = []
        for item in sorted(
            detections,
            key=lambda value: (
                float(value["block_bbox"][1]),
                float(value["block_bbox"][0]),
            ),
        ):
            bbox = item["block_bbox"]
            baseline = (float(bbox[1]) + float(bbox[3])) / 2.0
            tolerance = max(12.0, (float(bbox[3]) - float(bbox[1])) * 0.65)
            target = next(
                (
                    index
                    for index, previous in enumerate(baselines)
                    if abs(baseline - previous) <= tolerance
                ),
                None,
            )
            if target is None:
                baselines.append(baseline)
                groups.append([item])
            else:
                groups[target].append(item)
                baselines[target] = (
                    baselines[target] * (len(groups[target]) - 1) + baseline
                ) / len(groups[target])
        for group in groups:
            group.sort(key=lambda value: float(value["block_bbox"][0]))
        return groups

    @classmethod
    def _table_candidate(
        cls, detections: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        rows = cls._row_groups(detections)
        if len(rows) < 6:
            return None
        start = next(
            (index for index, row in enumerate(rows) if len(row) >= 4),
            None,
        )
        if start is None:
            return None
        table_rows = []
        for row in rows[start:]:
            if len(row) < 4:
                break
            table_rows.append(row)
        if len(table_rows) < 6:
            return None
        x_values = sorted(float(item["block_bbox"][0]) for row in table_rows for item in row)
        column_groups: list[list[float]] = []
        for value in x_values:
            if not column_groups or value - column_groups[-1][-1] > 55.0:
                column_groups.append([value])
            else:
                column_groups[-1].append(value)
        columns = [sum(group) / len(group) for group in column_groups]
        if len(columns) < 4 or len(columns) > 12:
            return None
        cells: list[list[str]] = []
        member_ids: set[str] = set()
        used_rows: list[list[dict[str, Any]]] = []
        for row in table_rows:
            values = [""] * len(columns)
            row_members: list[dict[str, Any]] = []
            for item in row:
                column = min(
                    range(len(columns)),
                    key=lambda index: abs(float(item["block_bbox"][0]) - columns[index]),
                )
                value = str(item.get("block_content") or "").strip()
                if values[column]:
                    values[column] += " " + value
                else:
                    values[column] = value
                row_members.append(item)
                if item.get("block_id"):
                    member_ids.add(str(item["block_id"]))
            if sum(bool(value) for value in values) < max(3, len(columns) - 1):
                break
            cells.append(values)
            used_rows.append(row_members)
        if len(cells) < 6:
            return None
        table_html = "<table>" + "".join(
            "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in row) + "</tr>"
            for row in cells
        ) + "</table>"
        all_members = [item for row in used_rows for item in row]
        bbox = [
            min(float(item["block_bbox"][0]) for item in all_members),
            min(float(item["block_bbox"][1]) for item in all_members),
            max(float(item["block_bbox"][2]) for item in all_members),
            max(float(item["block_bbox"][3]) for item in all_members),
        ]
        return {
            "block_label": "table",
            "block_content": table_html,
            "block_bbox": bbox,
            "block_order": min(int(item["block_order"]) for item in all_members),
            "block_id": f"rapidocr-table-{len(cells)}x{len(columns)}",
            "score": min(
                float(item["score"])
                for item in all_members
                if item.get("score") is not None
            )
            if any(item.get("score") is not None for item in all_members)
            else None,
            "table_rows": cells,
            "source_detection_ids": sorted(member_ids),
        }

    @classmethod
    def _grid_table_candidate(
        cls,
        detections: list[dict[str, Any]],
        image_path: Path,
    ) -> dict[str, Any] | None:
        """Recover a conservative table grid from raster lines and OCR boxes.

        This is deliberately Gold-free: it uses only the facsimile pixels and
        RapidOCR detection geometry.  A table is accepted only when a connected
        horizontal/vertical line component contains enough crossings and the
        OCR boxes populate a meaningful fraction of its cells.
        """
        if not image_path.is_file():
            return None
        try:
            import cv2  # type: ignore

            image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                return None
            height, width = image.shape[:2]
            binary = cv2.threshold(image, 200, 255, cv2.THRESH_BINARY_INV)[1]
            horizontal_kernel = max(12, width // 35)
            vertical_kernel = max(12, height // 35)
            horizontal_mask = cv2.morphologyEx(
                binary,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(
                    cv2.MORPH_RECT, (horizontal_kernel, 1)
                ),
            )
            vertical_mask = cv2.morphologyEx(
                binary,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(cv2.MORPH_RECT, (1, vertical_kernel)),
            )

            def line_records(mask: Any, horizontal: bool) -> list[list[float]]:
                records: list[list[float]] = []
                contours, _ = cv2.findContours(
                    mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                # Vertical borders can be short relative to the page (for
                # example a compact two-row table).  Crossing and occupancy
                # gates below reject isolated page rules.
                minimum = max(
                    80.0,
                    (width if horizontal else height)
                    * (0.28 if horizontal else 0.05),
                )
                for contour in contours:
                    x, y, box_width, box_height = cv2.boundingRect(contour)
                    length = float(box_width if horizontal else box_height)
                    thickness = float(box_height if horizontal else box_width)
                    if length < minimum or thickness > max(18.0, length * 0.08):
                        continue
                    records.append(
                        [float(x), float(y), float(x + box_width), float(y + box_height)]
                    )
                return records

            horizontal_lines = line_records(horizontal_mask, True)
            vertical_lines = line_records(vertical_mask, False)
            # Permit a compact 2-row grid only when four or more vertical
            # rules can form a complete, populated grid.
            if len(horizontal_lines) < 3 or len(vertical_lines) < 3:
                return None

            def intersects(horizontal: list[float], vertical: list[float]) -> bool:
                hx0, hy0, hx1, hy1 = horizontal
                vx0, vy0, vx1, vy1 = vertical
                return (
                    vx0 <= hx1
                    and vx1 >= hx0
                    and hy0 <= vy1
                    and hy1 >= vy0
                )

            horizontal_neighbors = [
                [index for index, line in enumerate(vertical_lines) if intersects(horizontal, line)]
                for horizontal in horizontal_lines
            ]
            vertical_neighbors = [
                [index for index, line in enumerate(horizontal_lines) if intersects(line, vertical)]
                for vertical in vertical_lines
            ]
            best: tuple[float, list[int], list[int]] | None = None
            visited_h: set[int] = set()
            for start in range(len(horizontal_lines)):
                if start in visited_h:
                    continue
                queue: deque[tuple[str, int]] = deque([("h", start)])
                component_h: set[int] = set()
                component_v: set[int] = set()
                while queue:
                    kind, current = queue.popleft()
                    if kind == "h":
                        if current in component_h:
                            continue
                        component_h.add(current)
                        visited_h.add(current)
                        queue.extend(("v", item) for item in horizontal_neighbors[current])
                    else:
                        if current in component_v:
                            continue
                        component_v.add(current)
                        queue.extend(("h", item) for item in vertical_neighbors[current])
                if len(component_h) < 3 or len(component_v) < 3:
                    continue
                crossing_score = float(len(component_h) * len(component_v))
                if best is None or crossing_score > best[0]:
                    best = (
                        crossing_score,
                        sorted(component_h),
                        sorted(component_v),
                    )
            if best is None:
                return None
            _, selected_h, selected_v = best
            h_lines = [horizontal_lines[index] for index in selected_h]
            v_lines = [vertical_lines[index] for index in selected_v]
            x_edges = sorted(
                {round((line[0] + line[2]) / 2.0, 1) for line in v_lines}
            )
            y_edges = sorted(
                {round((line[1] + line[3]) / 2.0, 1) for line in h_lines}
            )
            small_grid = len(y_edges) == 3
            if len(x_edges) < 3 or len(y_edges) < 3 or len(x_edges) > 16 or len(y_edges) > 32:
                return None
            if small_grid and len(x_edges) < 5:
                return None
            min_y_span = height * (0.04 if small_grid else 0.08)
            if (
                x_edges[-1] - x_edges[0] < width * 0.18
                or y_edges[-1] - y_edges[0] < min_y_span
            ):
                return None

            cells: list[list[str]] = [
                ["" for _ in range(len(x_edges) - 1)]
                for _ in range(len(y_edges) - 1)
            ]
            member_ids: set[str] = set()
            members: list[dict[str, Any]] = []
            for item in detections:
                bbox = item.get("block_bbox") or []
                if len(bbox) != 4:
                    continue
                center_x = (float(bbox[0]) + float(bbox[2])) / 2.0
                center_y = (float(bbox[1]) + float(bbox[3])) / 2.0
                if not (
                    x_edges[0] < center_x < x_edges[-1]
                    and y_edges[0] < center_y < y_edges[-1]
                ):
                    continue
                column = next(
                    (
                        index
                        for index in range(len(x_edges) - 1)
                        if x_edges[index] <= center_x <= x_edges[index + 1]
                    ),
                    None,
                )
                row = next(
                    (
                        index
                        for index in range(len(y_edges) - 1)
                        if y_edges[index] <= center_y <= y_edges[index + 1]
                    ),
                    None,
                )
                if row is None or column is None:
                    continue
                value = str(item.get("block_content") or "").strip()
                if not value:
                    continue
                cells[row][column] = (
                    f"{cells[row][column]} {value}".strip()
                    if cells[row][column]
                    else value
                )
                members.append(item)
                if item.get("block_id"):
                    member_ids.add(str(item["block_id"]))
            occupied = sum(bool(value) for row in cells for value in row)
            total_cells = len(cells) * len(cells[0])
            # A small grid must have every cell populated; otherwise a
            # two-column layout or a decorative separator can masquerade as
            # a 2x3 table (as seen in the robot-examples page).
            occupancy_floor = 1.0 if small_grid else 0.25
            if occupied < max(4, int(total_cells * occupancy_floor)):
                return None
            table_html = "<table>" + "".join(
                "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in row) + "</tr>"
                for row in cells
            ) + "</table>"
            return {
                "block_label": "table",
                "block_content": table_html,
                "block_bbox": [x_edges[0], y_edges[0], x_edges[-1], y_edges[-1]],
                "block_order": min(int(item.get("block_order") or 0) for item in members),
                "block_id": f"rapidocr-grid-table-{len(cells)}x{len(cells[0])}",
                "score": min(
                    float(item["score"])
                    for item in members
                    if item.get("score") is not None
                )
                if any(item.get("score") is not None for item in members)
                else None,
                "table_rows": cells,
                "source_detection_ids": sorted(member_ids),
                "table_detection_method": "raster-line-grid",
                "requires_review": True,
                "candidate_only": True,
            }
        except Exception:
            return None

    @classmethod
    def _aligned_numeric_table_candidate(
        cls,
        detections: list[dict[str, Any]],
        image_path: Path,
    ) -> dict[str, Any] | None:
        """Recover a line-less financial table from repeated aligned columns.

        Some scanned statements use only short underlines and whitespace, not
        a closed raster grid.  This candidate is intentionally strict: it
        requires two stable numeric columns, at least eight rows spanning a
        substantial page interval, and a left-hand label for nearly every
        numeric row.  It remains review-required and never replaces OCR facts.
        """
        if not image_path.is_file() or len(detections) < 24:
            return None
        try:
            import cv2  # type: ignore

            image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                return None
            height, width = image.shape[:2]
            numeric_pattern = re.compile(r"[0-9]")
            def center(item: dict[str, Any]) -> tuple[float, float]:
                bbox = item.get("block_bbox") or [0, 0, 0, 0]
                return (
                    (float(bbox[0]) + float(bbox[2])) / 2.0,
                    (float(bbox[1]) + float(bbox[3])) / 2.0,
                )

            value_items = [
                item
                for item in detections
                if center(item)[0] >= width * 0.68
                and numeric_pattern.search(str(item.get("block_content") or ""))
            ]
            if len(value_items) < 16:
                return None
            x_centers = sorted(center(item)[0] for item in value_items)
            x_groups: list[list[float]] = []
            for value in x_centers:
                if not x_groups or value - x_groups[-1][-1] > width * 0.07:
                    x_groups.append([value])
                else:
                    x_groups[-1].append(value)
            if len(x_groups) != 2 or min(len(group) for group in x_groups) < 8:
                return None
            value_columns = [sum(group) / len(group) for group in x_groups]

            value_items.sort(key=lambda item: center(item)[1])
            value_rows: list[list[dict[str, Any]]] = []
            row_centers: list[float] = []
            for item in value_items:
                _, y_value = center(item)
                target = next(
                    (
                        index
                        for index, previous in enumerate(row_centers)
                        if abs(y_value - previous) <= max(18.0, height * 0.014)
                    ),
                    None,
                )
                if target is None:
                    row_centers.append(y_value)
                    value_rows.append([item])
                else:
                    value_rows[target].append(item)
                    row_centers[target] = (
                        row_centers[target] * (len(value_rows[target]) - 1) + y_value
                    ) / len(value_rows[target])
            rows: list[list[str]] = []
            member_ids: set[str] = set()
            members: list[dict[str, Any]] = []
            for group, y_value in zip(value_rows, row_centers):
                assigned: list[dict[str, Any] | None] = [None, None]
                for item in sorted(group, key=lambda value: center(value)[0]):
                    column = min(
                        range(2), key=lambda index: abs(center(item)[0] - value_columns[index])
                    )
                    if assigned[column] is None:
                        assigned[column] = item
                if any(item is None for item in assigned):
                    continue
                label_candidates = [
                    item
                    for item in detections
                    if center(item)[0] < width * 0.60
                    and abs(center(item)[1] - y_value) <= max(30.0, height * 0.022)
                    and str(item.get("block_content") or "").strip()
                ]
                if not label_candidates:
                    continue
                label = min(
                    label_candidates,
                    key=lambda item: (
                        abs(center(item)[1] - y_value),
                        -float(item["block_bbox"][2]),
                    ),
                )
                note_candidates = [
                    item
                    for item in detections
                    if width * 0.56 <= center(item)[0] < width * 0.68
                    and abs(center(item)[1] - y_value) <= max(30.0, height * 0.022)
                ]
                note = min(
                    note_candidates,
                    key=lambda item: abs(center(item)[1] - y_value),
                    default=None,
                )
                row_items = [label, note, assigned[0], assigned[1]]
                values = [
                    str(item.get("block_content") or "").strip() if item else ""
                    for item in row_items
                ]
                rows.append(values)
                for item in row_items:
                    if item is not None:
                        members.append(item)
                        if item.get("block_id"):
                            member_ids.add(str(item["block_id"]))
            if len(rows) < 8:
                return None
            data_start = min(
                (value for value in row_centers if value >= height * 0.22),
                default=height,
            )
            header_years = [
                item
                for item in detections
                if "年" in str(item.get("block_content") or "")
                and width * 0.68 <= center(item)[0] <= width * 0.98
                and center(item)[1] < data_start
            ]
            header_notes = [
                item
                for item in detections
                if "附" in str(item.get("block_content") or "")
                and width * 0.56 <= center(item)[0] < width * 0.68
                and center(item)[1] < data_start
            ]
            if len(header_years) >= 2:
                header_years.sort(key=lambda item: center(item)[0])
                header_note = min(
                    header_notes,
                    key=lambda item: abs(center(item)[1] - center(header_years[0])[1]),
                    default=None,
                )
                header_items = [header_note, header_years[-2], header_years[-1]]
                rows.insert(
                    0,
                    [
                        "",
                        str(header_note.get("block_content") or "") if header_note else "",
                        str(header_items[1].get("block_content") or ""),
                        str(header_items[2].get("block_content") or ""),
                    ],
                )
                for item in header_items:
                    if item is not None:
                        members.append(item)
                        if item.get("block_id"):
                            member_ids.add(str(item["block_id"]))
            nonempty_labels = sum(bool(row[0]) for row in rows)
            if nonempty_labels < int(len(rows) * 0.85):
                return None
            y_values = [center(item)[1] for item in members]
            if max(y_values) - min(y_values) < height * 0.30:
                return None
            table_html = "<table>" + "".join(
                "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in row) + "</tr>"
                for row in rows
            ) + "</table>"
            return {
                "block_label": "table",
                "block_content": table_html,
                "block_bbox": [
                    min(float(item["block_bbox"][0]) for item in members),
                    min(float(item["block_bbox"][1]) for item in members),
                    max(float(item["block_bbox"][2]) for item in members),
                    max(float(item["block_bbox"][3]) for item in members),
                ],
                "block_order": min(int(item.get("block_order") or 0) for item in members),
                "block_id": f"rapidocr-aligned-table-{len(rows)}x4",
                "score": min(
                    float(item["score"])
                    for item in members
                    if item.get("score") is not None
                )
                if any(item.get("score") is not None for item in members)
                else None,
                "table_rows": rows,
                "source_detection_ids": sorted(member_ids),
                "table_detection_method": "aligned-numeric-columns",
                "requires_review": True,
                "candidate_only": True,
            }
        except Exception:
            return None
        try:
            import cv2  # type: ignore

            image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                return None
            height, width = image.shape[:2]
            binary = cv2.threshold(image, 200, 255, cv2.THRESH_BINARY_INV)[1]
            horizontal_kernel = max(12, width // 35)
            vertical_kernel = max(12, height // 35)
            horizontal_mask = cv2.morphologyEx(
                binary,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(
                    cv2.MORPH_RECT, (horizontal_kernel, 1)
                ),
            )
            vertical_mask = cv2.morphologyEx(
                binary,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(cv2.MORPH_RECT, (1, vertical_kernel)),
            )

            def line_records(mask: Any, horizontal: bool) -> list[list[float]]:
                records: list[list[float]] = []
                contours, _ = cv2.findContours(
                    mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                # Vertical borders are often shorter than the page height
                # (for example a six-row table occupying only the middle
                # 15% of a scanned page).  Keep the horizontal threshold
                # conservative, but allow shorter vertical borders; the
                # connected-crossing and cell-occupancy gates below still
                # reject isolated rules and page decorations.
                minimum = max(80.0, (width if horizontal else height) * (0.28 if horizontal else 0.05))
                for contour in contours:
                    x, y, box_width, box_height = cv2.boundingRect(contour)
                    length = float(box_width if horizontal else box_height)
                    thickness = float(box_height if horizontal else box_width)
                    if length < minimum or thickness > max(18.0, length * 0.08):
                        continue
                    records.append(
                        [float(x), float(y), float(x + box_width), float(y + box_height)]
                    )
                return records

            horizontal_lines = line_records(horizontal_mask, True)
            vertical_lines = line_records(vertical_mask, False)
            # Permit a deliberately narrow 2-row grid as a second path. A
            # short probability/table box can have only three horizontal
            # rules, while still being unambiguous when four or more vertical
            # rules cross every row and all cells contain OCR text.
            if len(horizontal_lines) < 3 or len(vertical_lines) < 3:
                return None

            def intersects(horizontal: list[float], vertical: list[float]) -> bool:
                hx0, hy0, hx1, hy1 = horizontal
                vx0, vy0, vx1, vy1 = vertical
                return (
                    vx0 <= hx1
                    and vx1 >= hx0
                    and hy0 <= vy1
                    and hy1 >= vy0
                )

            horizontal_neighbors = [
                [index for index, line in enumerate(vertical_lines) if intersects(horizontal, line)]
                for horizontal in horizontal_lines
            ]
            vertical_neighbors = [
                [index for index, line in enumerate(horizontal_lines) if intersects(line, vertical)]
                for vertical in vertical_lines
            ]
            best: tuple[float, list[int], list[int]] | None = None
            visited_h: set[int] = set()
            for start in range(len(horizontal_lines)):
                if start in visited_h:
                    continue
                queue: deque[tuple[str, int]] = deque([("h", start)])
                component_h: set[int] = set()
                component_v: set[int] = set()
                while queue:
                    kind, current = queue.popleft()
                    if kind == "h":
                        if current in component_h:
                            continue
                        component_h.add(current)
                        visited_h.add(current)
                        queue.extend(("v", item) for item in horizontal_neighbors[current])
                    else:
                        if current in component_v:
                            continue
                        component_v.add(current)
                        queue.extend(("h", item) for item in vertical_neighbors[current])
                if len(component_h) < 3 or len(component_v) < 3:
                    continue
                # A genuine grid has repeated crossings; a single separator
                # intersecting page edges should not win this score.
                crossing_score = float(len(component_h) * len(component_v))
                if best is None or crossing_score > best[0]:
                    best = (
                        crossing_score,
                        sorted(component_h),
                        sorted(component_v),
                    )
            if best is None:
                return None
            _, selected_h, selected_v = best
            h_lines = [horizontal_lines[index] for index in selected_h]
            v_lines = [vertical_lines[index] for index in selected_v]
            x_edges = sorted(
                {round((line[0] + line[2]) / 2.0, 1) for line in v_lines}
            )
            y_edges = sorted(
                {round((line[1] + line[3]) / 2.0, 1) for line in h_lines}
            )
            small_grid = len(y_edges) == 3
            if len(x_edges) < 3 or len(y_edges) < 3 or len(x_edges) > 16 or len(y_edges) > 32:
                return None
            if small_grid and len(x_edges) < 5:
                return None
            min_y_span = height * (0.04 if small_grid else 0.08)
            if x_edges[-1] - x_edges[0] < width * 0.18 or y_edges[-1] - y_edges[0] < min_y_span:
                return None

            cells: list[list[str]] = [
                ["" for _ in range(len(x_edges) - 1)]
                for _ in range(len(y_edges) - 1)
            ]
            member_ids: set[str] = set()
            members: list[dict[str, Any]] = []
            for item in detections:
                bbox = item.get("block_bbox") or []
                if len(bbox) != 4:
                    continue
                center_x = (float(bbox[0]) + float(bbox[2])) / 2.0
                center_y = (float(bbox[1]) + float(bbox[3])) / 2.0
                if not (x_edges[0] < center_x < x_edges[-1] and y_edges[0] < center_y < y_edges[-1]):
                    continue
                column = next(
                    (index for index in range(len(x_edges) - 1) if x_edges[index] <= center_x <= x_edges[index + 1]),
                    None,
                )
                row = next(
                    (index for index in range(len(y_edges) - 1) if y_edges[index] <= center_y <= y_edges[index + 1]),
                    None,
                )
                if row is None or column is None:
                    continue
                value = str(item.get("block_content") or "").strip()
                if not value:
                    continue
                if cells[row][column]:
                    cells[row][column] += " " + value
                else:
                    cells[row][column] = value
                members.append(item)
                if item.get("block_id"):
                    member_ids.add(str(item["block_id"]))
            occupied = sum(bool(value) for row in cells for value in row)
            total_cells = len(cells) * len(cells[0])
            occupancy_floor = 1.0 if small_grid else 0.25
            if occupied < max(4, int(total_cells * occupancy_floor)):
                return None
            table_html = "<table>" + "".join(
                "<tr>" + "".join(f"<td>{html.escape(value)}</td>" for value in row) + "</tr>"
                for row in cells
            ) + "</table>"
            return {
                "block_label": "table",
                "block_content": table_html,
                "block_bbox": [x_edges[0], y_edges[0], x_edges[-1], y_edges[-1]],
                "block_order": min(int(item.get("block_order") or 0) for item in members),
                "block_id": f"rapidocr-grid-table-{len(cells)}x{len(cells[0])}",
                "score": min(
                    float(item["score"])
                    for item in members
                    if item.get("score") is not None
                )
                if any(item.get("score") is not None for item in members)
                else None,
                "table_rows": cells,
                "source_detection_ids": sorted(member_ids),
                "table_detection_method": "raster-line-grid",
                "requires_review": True,
                "candidate_only": True,
            }
        except Exception:
            # Table recovery is an optional candidate layer.  OCR text must
            # remain available when image dependencies or morphology fail.
            return None

    @classmethod
    def _page_result(cls, engine: Any, image_path: Path, page_number: int) -> dict[str, Any]:
        result = engine(str(image_path))
        raw_texts_value = getattr(result, "txts", None)
        raw_boxes_value = getattr(result, "boxes", None)
        raw_scores_value = getattr(result, "scores", None)
        raw_texts = list(raw_texts_value) if raw_texts_value is not None else []
        raw_boxes = list(raw_boxes_value) if raw_boxes_value is not None else []
        raw_scores = list(raw_scores_value) if raw_scores_value is not None else []
        detections: list[dict[str, Any]] = []
        for index, text in enumerate(raw_texts):
            if index >= len(raw_boxes):
                break
            poly = cls._flatten_poly(raw_boxes[index])
            x_values = poly[0::2]
            y_values = poly[1::2]
            bbox = [
                min(x_values or [0.0]),
                min(y_values or [0.0]),
                max(x_values or [0.0]),
                max(y_values or [0.0]),
            ]
            detections.append(
                {
                    "block_label": "text",
                    "block_content": str(text),
                    "block_bbox": bbox,
                    "block_polygon": poly,
                    "block_order": index,
                    "block_id": f"rapidocr-p{page_number}-b{index + 1}",
                    "score": float(raw_scores[index])
                    if index < len(raw_scores)
                    else None,
                    "_sort": (min(y_values or [0.0]), min(x_values or [0.0])),
                }
            )
        detections.sort(key=lambda item: item["_sort"])
        for order, item in enumerate(detections):
            item["block_order"] = order
            item.pop("_sort", None)
        # Reflow boxes that share a text baseline into line-level blocks.  The
        # raw per-box detections remain attached for audit and coordinates, but
        # line-level content makes Markdown/HTML usable and avoids splitting a
        # bilingual title or table row into unrelated paragraphs.
        line_groups: list[list[dict[str, Any]]] = []
        baselines: list[float] = []
        for item in detections:
            bbox = item["block_bbox"]
            baseline = (float(bbox[1]) + float(bbox[3])) / 2.0
            line_height = max(1.0, float(bbox[3]) - float(bbox[1]))
            tolerance = max(12.0, line_height * 0.65)
            target = next(
                (
                    index
                    for index, previous in enumerate(baselines)
                    if abs(baseline - previous) <= tolerance
                ),
                None,
            )
            if target is None:
                baselines.append(baseline)
                line_groups.append([item])
            else:
                line_groups[target].append(item)
                baselines[target] = (
                    baselines[target] * (len(line_groups[target]) - 1) + baseline
                ) / len(line_groups[target])
        line_detections: list[dict[str, Any]] = []
        for line_order, group in enumerate(line_groups):
            group.sort(key=lambda item: float(item["block_bbox"][0]))
            left = min(float(item["block_bbox"][0]) for item in group)
            bottom = min(float(item["block_bbox"][1]) for item in group)
            right = max(float(item["block_bbox"][2]) for item in group)
            top = max(float(item["block_bbox"][3]) for item in group)
            line_detections.append(
                {
                    "block_label": "text",
                    "block_content": cls._join_line_text(group),
                    "block_bbox": [left, bottom, right, top],
                    "block_order": line_order,
                    "block_id": f"rapidocr-line-p{page_number}-b{line_order + 1}",
                    "score": min(
                        float(item["score"])
                        for item in group
                        if item.get("score") is not None
                    )
                    if any(item.get("score") is not None for item in group)
                    else None,
                    "source_detection_ids": [item["block_id"] for item in group],
                }
            )
        table = cls._table_candidate(detections)
        grid_table = cls._grid_table_candidate(detections, image_path)
        if table is None and grid_table is not None:
            table = grid_table
        aligned_table = cls._aligned_numeric_table_candidate(detections, image_path)
        if table is None and aligned_table is not None:
            table = aligned_table
        if table is not None:
            table_members = set(table["source_detection_ids"])
            line_detections = [
                item
                for item in line_detections
                if not table_members.intersection(item.get("source_detection_ids") or [])
            ]
            line_detections.append(table)
            line_detections.sort(key=lambda item: int(item["block_order"]))
        markdown_lines = [
            str(item.get("block_content") or "") for item in line_detections
        ]
        markdown_text = "\n".join(markdown_lines).strip()
        image = getattr(result, "img", None)
        height = int(image.shape[0]) if image is not None else None
        width = int(image.shape[1]) if image is not None else None
        text = "\n".join(item["block_content"] for item in line_detections).strip()
        return {
            "page_index": page_number - 1,
            "width": width,
            "height": height,
            "parsing_res_list": line_detections,
            "ocr_detections": detections,
            "detection_count": len(detections),
            "table_detected": table is not None,
            "table_rows": table.get("table_rows") if table is not None else [],
            "table_html": table.get("block_content") if table is not None else "",
            "text": text,
            "markdown_text": markdown_text,
            "replacement_characters": text.count("\ufffd"),
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest.get("modes", ["cpu-raster-ocr"]):
            raise ValueError(f"Unsupported RapidOCR mode: {mode}")
        if source.suffix.casefold() != ".pdf":
            raise ValueError("RapidOCR adapter only accepts PDF input")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(f"RapidOCR doctor failed: {health['missing']}")
        raw_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        facsimile = render_pdf_facsimile(source, raw_dir)
        (raw_dir / "facsimile-manifest.json").write_text(
            json.dumps(facsimile, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        engine = self._load_engine()
        pages: list[dict[str, Any]] = []
        for page in facsimile.get("pages", []):
            image_path = raw_dir / str(page["source_asset"])
            pages.append(
                self._page_result(engine, image_path, int(page["page"]))
            )
        structured_path = raw_dir / "_falconest_rapidocr_pages.json"
        structured_path.write_text(
            json.dumps(
                {
                    "schema_version": "falconest-rapidocr-pages-1.0",
                    "rapidocr_pages": pages,
                    "device": "cpu",
                    "claim_boundary": (
                        "CPU OCR text candidates only; formula, table, image semantics "
                        "and reading order require downstream specialist review."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        markdown = "\n\n---\n\n".join(
            str(page.get("text") or "") for page in pages
        ).strip() + "\n"
        markdown_path = raw_dir / f"{source.stem}.md"
        markdown_path.write_text(markdown, encoding="utf-8", newline="\n")
        # Keep the protocol-specific name as an auditable alias while exposing
        # the conventional raw artifact expected by the challenge evaluator.
        (raw_dir / "_falconest_rapidocr_pages.md").write_text(
            markdown, encoding="utf-8", newline="\n"
        )
        html_pages = []
        for page_number, page in enumerate(pages, 1):
            paragraphs = "".join(
                f"<p data-order=\"{index}\">{html.escape(str(item.get('block_content') or ''))}</p>"
                for index, item in enumerate(page.get("parsing_res_list") or [])
            )
            html_pages.append(
                f"<section data-page=\"{page_number}\">{paragraphs}</section>"
            )
        (raw_dir / f"{source.stem}.html").write_text(
            "<!doctype html><meta charset=\"utf-8\"><article>"
            + "<hr>".join(html_pages)
            + "</article>\n",
            encoding="utf-8",
            newline="\n",
        )
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=markdown_path,
            structured_path=structured_path,
            elapsed_seconds=time.monotonic() - started,
            command=["python-library", "rapidocr", "onnxruntime", "cpu"],
        )
