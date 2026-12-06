from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.adapters.native_pdf_layout import NativePdfLayoutAdapter
from pipeline.adapters.native_pdf_object import render_pdf_facsimile
from pipeline.adapters.rapidocr import RapidOCRAdapter
from pipeline.registry import load_adapter


class NativeOcrHybridAdapter(FrameworkAdapter):
    """Route each page to native PDF extraction or CPU OCR.

    The native path is preferred when the page contains a sufficiently dense
    visible text layer.  A page with no usable text-layer block, or with only
    sparse text over a large raster region, is sent to RapidOCR using the same
    PDFium facsimile.  Both routes retain their evidence and route decision in
    the raw protocol so later evaluation can reject a silent fallback or a
    false 100% claim.
    """

    def _rapid_adapter(self) -> RapidOCRAdapter:
        adapter = load_adapter("rapidocr", "3.9.2")
        if not isinstance(adapter, RapidOCRAdapter):
            raise TypeError("rapidocr registry entry did not load RapidOCRAdapter")
        return adapter

    def doctor(self) -> dict[str, Any]:
        native_missing: list[str] = []
        native_versions: dict[str, str] = {}
        try:
            import pypdf

            native_versions["pypdf"] = str(pypdf.__version__)
        except ImportError:
            native_missing.append("pypdf")
        try:
            import pypdfium2

            native_versions["pypdfium2"] = str(pypdfium2.PYPDFIUM_INFO.version)
        except ImportError:
            native_missing.append("pypdfium2")
        rapid = self._rapid_adapter().doctor()
        missing = native_missing + [f"rapidocr:{item}" for item in rapid["missing"]]
        return {
            "framework": "native-ocr-hybrid",
            "version": self.version,
            "mode": self.manifest.get("default_mode", "native-first-cpu-ocr-fallback"),
            "ok": not missing,
            "offline": True,
            "device": "cpu",
            "missing": missing,
            "routes": {
                "native_pdf_layout": not native_missing,
                "rapidocr_cpu": rapid["ok"],
            },
            "libraries": {**native_versions, **rapid.get("libraries", {})},
        }

    @staticmethod
    def _native_probe(page: dict[str, Any]) -> dict[str, Any]:
        fragments = page.get("parsing_res_list")
        if not isinstance(fragments, list):
            fragments = []
        usable = [
            item
            for item in fragments
            if isinstance(item, dict)
            and str(item.get("block_label") or "text") != "image"
            and str(item.get("block_content") or "").strip()
        ]
        chars = sum(len(str(item.get("block_content") or "")) for item in usable)
        page_width = max(0.0, float(page.get("width") or 0.0))
        page_height = max(0.0, float(page.get("height") or 0.0))
        page_area = page_width * page_height

        def area(item: dict[str, Any]) -> float:
            bbox = item.get("block_bbox")
            if not isinstance(bbox, list) or len(bbox) < 4:
                return 0.0
            try:
                x0, y0, x1, y1 = (float(value) for value in bbox[:4])
            except (TypeError, ValueError):
                return 0.0
            return max(0.0, x1 - x0) * max(0.0, y1 - y0)

        text_area = sum(area(item) for item in usable)
        image_blocks = [
            item
            for item in fragments
            if isinstance(item, dict) and str(item.get("block_label") or "") == "image"
        ]
        image_area = sum(area(item) for item in image_blocks)
        text_area_ratio = text_area / page_area if page_area else 0.0
        image_area_ratio = image_area / page_area if page_area else 0.0
        # This is intentionally conservative.  A page with a real text layer
        # remains native unless a large raster region is accompanied by only a
        # tiny amount of selectable text (common in scanned PDFs with a page
        # number or an OCR stub).  It is a routing signal, never a quality claim.
        sparse_text_layer = bool(usable) and image_area_ratio >= 0.20 and (
            chars < 120 or text_area_ratio < 0.015
        )
        return {
            "usable": bool(usable),
            "visible_characters": chars,
            "visible_fragments": len(usable),
            "text_area_ratio": round(text_area_ratio, 8),
            "image_area_ratio": round(image_area_ratio, 8),
            "image_blocks": len(image_blocks),
            "sparse_text_layer": sparse_text_layer,
        }

    @classmethod
    def _native_route_decision(cls, page: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        probe = cls._native_probe(page)
        if not probe["usable"]:
            return False, "no_visible_text_layer", probe
        if probe["sparse_text_layer"]:
            return False, "sparse_text_layer_with_large_raster", probe
        return True, "visible_text_layer", probe

    @classmethod
    def _native_usable(cls, page: dict[str, Any]) -> tuple[bool, int, int]:
        """Compatibility probe retained for callers that only need counts."""
        probe = cls._native_probe(page)
        return bool(probe["usable"]), int(probe["visible_characters"]), int(
            probe["visible_fragments"]
        )

    @staticmethod
    def _native_markdown(page: dict[str, Any]) -> str:
        parts: list[str] = []
        attached_captions = {
            str(item.get("caption") or "").strip()
            for item in page.get("parsing_res_list", [])
            if isinstance(item, dict)
            and item.get("block_label") == "image"
            and item.get("caption")
        }
        for item in page.get("parsing_res_list", []):
            if not isinstance(item, dict):
                continue
            label = str(item.get("block_label") or "text")
            content = str(item.get("block_content") or "").strip()
            if label != "image" and content in attached_captions:
                continue
            if label == "table" and content:
                parts.append(content)
            elif label == "formula" and content:
                latex = str((item.get("formula_semantics") or {}).get("latex") or "")
                parts.append(f"{content}\n\n\\({latex}\\)" if latex else content)
            elif label == "image":
                path = str(item.get("img_path") or "")
                value = f"![Image on page {int(page.get('page_index') or 0) + 1}]({path})"
                if item.get("caption"):
                    value += f"\n\n*{str(item['caption']).strip()}*"
                parts.append(value)
            elif content:
                parts.append(content)
        return "\n\n".join(parts)

    @staticmethod
    def _ocr_markdown(page: dict[str, Any]) -> str:
        value = str(page.get("markdown_text") or page.get("text") or "").strip()
        overlays = page.get("native_overlay")
        overlay_blocks = overlays.get("blocks") if isinstance(overlays, dict) else []
        if not isinstance(overlay_blocks, list):
            overlay_blocks = []
        overlay_text = [
            str(item.get("block_content") or "").strip()
            for item in overlay_blocks
            if isinstance(item, dict) and str(item.get("block_content") or "").strip()
        ]
        if overlay_text:
            suffix = "\n\n".join(overlay_text)
            value = f"{value}\n\n{suffix}" if value else suffix
        return value

    @staticmethod
    def _table_header(table: dict[str, Any]) -> tuple[str, ...]:
        rows = table.get("table_rows")
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], list):
            return ()
        return tuple(
            re.sub(r"\s+", " ", str(value or "")).strip().casefold()
            for value in rows[0]
        )

    @staticmethod
    def _bbox_area(bbox: object) -> float:
        if not isinstance(bbox, list) or len(bbox) < 4:
            return 0.0
        try:
            x0, y0, x1, y1 = (float(value) for value in bbox[:4])
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, x1 - x0) * max(0.0, y1 - y0)

    @staticmethod
    def _bbox_intersection(left: object, right: object) -> float:
        if not isinstance(left, list) or len(left) < 4:
            return 0.0
        if not isinstance(right, list) or len(right) < 4:
            return 0.0
        try:
            x0 = max(float(left[0]), float(right[0]))
            y0 = max(float(left[1]), float(right[1]))
            x1 = min(float(left[2]), float(right[2]))
            y1 = min(float(left[3]), float(right[3]))
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, x1 - x0) * max(0.0, y1 - y0)

    @staticmethod
    def _scaled_bbox(
        bbox: object,
        *,
        source_width: float,
        source_height: float,
        target_width: float,
        target_height: float,
    ) -> list[float] | None:
        if not isinstance(bbox, list) or len(bbox) < 4:
            return None
        try:
            values = [float(value) for value in bbox[:4]]
        except (TypeError, ValueError):
            return None
        scale_x = target_width / source_width if source_width > 0 else 1.0
        scale_y = target_height / source_height if source_height > 0 else 1.0
        return [
            values[0] * scale_x,
            values[1] * scale_y,
            values[2] * scale_x,
            values[3] * scale_y,
        ]

    @staticmethod
    def _overlay_text(value: object) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip().casefold()

    @classmethod
    def _merge_native_overlay(
        cls,
        native_page: dict[str, Any],
        ocr_page: dict[str, Any],
    ) -> dict[str, Any]:
        """Preserve native fragments that sit outside a scanned raster.

        OCR coordinates are usually raster pixels while native PDF coordinates
        are points.  Every retained fragment is therefore transformed into the
        OCR page coordinate system and keeps its original bbox in an explicit
        evidence field.  Text inside the raster or duplicated by OCR is
        rejected conservatively; uncertain candidates remain review-only.
        """
        native_width = max(0.0, float(native_page.get("width") or 0.0))
        native_height = max(0.0, float(native_page.get("height") or 0.0))
        ocr_width = max(0.0, float(ocr_page.get("width") or native_width))
        ocr_height = max(0.0, float(ocr_page.get("height") or native_height))
        native_items = native_page.get("parsing_res_list")
        native_items = native_items if isinstance(native_items, list) else []
        ocr_items = ocr_page.get("parsing_res_list")
        ocr_items = ocr_items if isinstance(ocr_items, list) else []
        image_boxes: list[list[float]] = []
        for item in native_items:
            if not isinstance(item, dict) or item.get("block_label") != "image":
                continue
            scaled = cls._scaled_bbox(
                item.get("block_bbox"),
                source_width=native_width,
                source_height=native_height,
                target_width=ocr_width,
                target_height=ocr_height,
            )
            if scaled is not None:
                image_boxes.append(scaled)

        ocr_texts = {
            cls._overlay_text(item.get("block_content"))
            for item in ocr_items
            if isinstance(item, dict) and cls._overlay_text(item.get("block_content"))
        }
        retained: list[dict[str, Any]] = []
        rejected_inside_raster = 0
        rejected_duplicate = 0
        for item in native_items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("block_label") or "text")
            content = str(item.get("block_content") or "").strip()
            if label == "image" or not content:
                continue
            original_bbox = item.get("block_bbox")
            bbox = cls._scaled_bbox(
                original_bbox,
                source_width=native_width,
                source_height=native_height,
                target_width=ocr_width,
                target_height=ocr_height,
            )
            if bbox is None:
                continue
            candidate_area = cls._bbox_area(bbox)
            if candidate_area <= 0:
                continue
            raster_overlap = max(
                (
                    cls._bbox_intersection(bbox, image_bbox) / candidate_area
                    for image_bbox in image_boxes
                ),
                default=0.0,
            )
            if raster_overlap > 0.20:
                rejected_inside_raster += 1
                continue
            normalized = cls._overlay_text(content)
            if normalized in ocr_texts:
                rejected_duplicate += 1
                continue
            overlay = dict(item)
            overlay["block_bbox"] = bbox
            overlay["native_source_bbox"] = list(original_bbox[:4]) if isinstance(original_bbox, list) else original_bbox
            overlay["source_route"] = "native_pdf_layout"
            overlay["route_reason"] = "native_overlay_outside_raster"
            overlay["candidate_only"] = True
            overlay["requires_review"] = True
            overlay["block_id"] = f"native-overlay-p{int(native_page.get('page_index') or 0) + 1}-{len(retained) + 1:02d}"
            retained.append(overlay)

        merged = [item for item in ocr_items if isinstance(item, dict)] + retained
        merged.sort(
            key=lambda item: (
                float((item.get("block_bbox") or [0, 0])[1]),
                float((item.get("block_bbox") or [0, 0])[0]),
            )
        )
        for order, item in enumerate(merged):
            item["block_order"] = order
        ocr_page["parsing_res_list"] = merged
        ocr_page["native_overlay"] = {
            "enabled": True,
            "blocks": retained,
            "retained_blocks": len(retained),
            "rejected_inside_raster": rejected_inside_raster,
            "rejected_duplicate": rejected_duplicate,
            "candidate_only": True,
            "requires_review": bool(retained),
            "coordinate_transform": {
                "source_width": native_width,
                "source_height": native_height,
                "target_width": ocr_width,
                "target_height": ocr_height,
            },
        }
        return ocr_page

    @classmethod
    def _annotate_cross_page_tables(cls, pages: list[dict[str, Any]]) -> None:
        """Link repeated-header table segments without flattening page copies.

        Each page keeps its own rows for page-level copying and evaluation.  A
        repeated normalized header plus adjacent pages is enough to add a
        review-only continuation link; no cells are merged or rewritten.
        """
        records: list[tuple[int, dict[str, Any]]] = []
        for page_index, page in enumerate(pages):
            for item in page.get("parsing_res_list") or []:
                if not isinstance(item, dict) or item.get("block_label") != "table":
                    continue
                if cls._table_header(item):
                    records.append((page_index, item))
        groups: list[list[tuple[int, dict[str, Any]]]] = []
        current: list[tuple[int, dict[str, Any]]] = []
        for record in records:
            if current:
                previous_page, previous_table = current[-1]
                compatible = (
                    record[0] == previous_page + 1
                    and cls._table_header(record[1]) == cls._table_header(previous_table)
                    and len(record[1].get("table_rows") or []) >= 2
                )
                if not compatible:
                    if len(current) >= 2:
                        groups.append(current)
                    current = []
            if not current:
                current = [record]
            else:
                current.append(record)
        if len(current) >= 2:
            groups.append(current)
        for group_number, group in enumerate(groups, 1):
            start_page = group[0][0] + 1
            table_id = f"cross-page-table-p{start_page:04d}-{group_number:02d}"
            header = list(cls._table_header(group[0][1]))
            for part, (page_index, table) in enumerate(group, 1):
                table["cross_page_table"] = {
                    "id": table_id,
                    "part": part,
                    "parts": len(group),
                    "page": page_index + 1,
                    "start_page": group[0][0] + 1,
                    "end_page": group[-1][0] + 1,
                    "header_signature": header,
                    "continuation": part > 1,
                    "continues_from_page": page_index if part > 1 else None,
                    "continues_to_page": page_index + 2 if part < len(group) else None,
                    "candidate_only": True,
                    "requires_review": True,
                }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest.get("modes", ["native-first-cpu-ocr-fallback"]):
            raise ValueError(f"Unsupported native-ocr-hybrid mode: {mode}")
        if source.suffix.casefold() != ".pdf":
            raise ValueError("native-ocr-hybrid only accepts PDF input")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(f"Native/OCR hybrid doctor failed: {health['missing']}")
        from pypdf import PdfReader

        raw_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        reader = PdfReader(str(source), strict=False)
        facsimile = render_pdf_facsimile(source, raw_dir)
        (raw_dir / "facsimile-manifest.json").write_text(
            json.dumps(facsimile, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        native_pages: list[dict[str, Any]] = []
        image_by_page = {
            int(record.get("page") or 0): raw_dir / str(record.get("source_asset") or "")
            for record in facsimile.get("pages", [])
            if isinstance(record, dict)
        }
        for index, pdf_page in enumerate(reader.pages, 1):
            native_pages.append(
                NativePdfLayoutAdapter._page_result(
                    pdf_page,
                    index,
                    raw_dir,
                    image_by_page.get(index),
                )
            )
        route_counts = {"native_pdf_layout": 0, "rapidocr_cpu": 0}
        route_reason_counts: dict[str, int] = {}
        pages: list[dict[str, Any]] = []
        rapid_adapter: RapidOCRAdapter | None = None
        engine: Any = None
        for index, native_page in enumerate(native_pages, 1):
            use_native, route_reason, native_probe = self._native_route_decision(native_page)
            if use_native:
                page = native_page
                page["route"] = "native_pdf_layout"
                page["route_reason"] = route_reason
                page["input_modality"] = "native-pdf-text-layer"
                route_counts["native_pdf_layout"] += 1
            else:
                if rapid_adapter is None:
                    rapid_adapter = self._rapid_adapter()
                    engine = rapid_adapter._load_engine()
                image_path = image_by_page.get(index)
                if image_path is None or not image_path.is_file():
                    raise RuntimeError(f"Missing facsimile image for page {index}")
                page = RapidOCRAdapter._page_result(engine, image_path, index)
                page["route"] = "rapidocr_cpu"
                page["route_reason"] = route_reason
                page["input_modality"] = "raster-facsimile"
                if mode == "native-first-cpu-ocr-fallback-with-native-overlays":
                    self._merge_native_overlay(native_page, page)
                route_counts["rapidocr_cpu"] += 1
            native_probe["route_selected"] = page["route"]
            page["native_probe"] = native_probe
            route_reason_counts[route_reason] = route_reason_counts.get(route_reason, 0) + 1
            pages.append(page)
        self._annotate_cross_page_tables(pages)
        markdown_pages = [
            self._native_markdown(page)
            if page.get("route") == "native_pdf_layout"
            else self._ocr_markdown(page)
            for page in pages
        ]
        structured_path = raw_dir / "_falconest_native_ocr_hybrid_pages.json"
        markdown_path = raw_dir / "_falconest_native_ocr_hybrid_pages.md"
        payload = {
            "schema_version": "falconest-native-ocr-hybrid-pages-1.0",
            "hybrid_pdf_pages": pages,
            "facsimile": facsimile,
            "route_counts": route_counts,
            "route_reason_counts": route_reason_counts,
            "claim_boundary": (
                "CPU hybrid candidate. Native text is retained when visible; empty text-layer pages use "
                "RapidOCR candidates. Formula semantics, table topology, image semantics, reading order, "
                "and unseen-holdout accuracy remain review-required."
            ),
        }
        structured_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        markdown = "\n\n---\n\n".join(markdown_pages).rstrip() + "\n"
        markdown_path.write_text(markdown, encoding="utf-8", newline="\n")
        (raw_dir / f"{source.stem}.md").write_text(markdown, encoding="utf-8", newline="\n")
        html_pages: list[str] = []
        for number, page in enumerate(pages, 1):
            route = html.escape(str(page.get("route") or ""), quote=True)
            if page.get("route") == "native_pdf_layout":
                fragments: list[str] = []
                for i, item in enumerate(page.get("parsing_res_list") or []):
                    if not isinstance(item, dict):
                        continue
                    label = str(item.get("block_label") or "text")
                    content = str(item.get("block_content") or "")
                    if label == "image":
                        src = html.escape(str(item.get("img_path") or ""), quote=True)
                        caption = html.escape(str(item.get("caption") or ""))
                        fragments.append(
                            f'<figure data-block-type="image" data-order="{i}">'
                            f'<img src="{src}" alt="Image on page {number}">'
                            f'{f"<figcaption>{caption}</figcaption>" if caption else ""}</figure>'
                        )
                    elif label == "table" and content:
                        continuation = item.get("cross_page_table") or {}
                        table_id = html.escape(str(continuation.get("id") or ""), quote=True)
                        attr = f' data-cross-page-table="{table_id}"' if table_id else ""
                        fragments.append(
                            f'<div data-block-type="table" data-order="{i}"{attr}>{content}</div>'
                        )
                    elif label == "formula" and content:
                        latex = html.escape(
                            str((item.get("formula_semantics") or {}).get("latex") or ""),
                            quote=True,
                        )
                        attr = f' data-latex="{latex}"' if latex else ""
                        fragments.append(
                            f'<div data-block-type="formula" data-order="{i}"{attr}>'
                            f"{html.escape(content)}</div>"
                        )
                    elif content:
                        fragments.append(
                            f'<p data-order="{i}">{html.escape(content)}</p>'
                        )
                body = "".join(fragments)
            else:
                base_markdown = str(
                    page.get("markdown_text") or page.get("text") or ""
                ).strip()
                body = f"<p>{html.escape(base_markdown)}</p>"
                overlay = page.get("native_overlay")
                overlay_blocks = overlay.get("blocks") if isinstance(overlay, dict) else []
                if isinstance(overlay_blocks, list):
                    for item in overlay_blocks:
                        if not isinstance(item, dict):
                            continue
                        content = html.escape(str(item.get("block_content") or ""))
                        if content:
                            body += (
                                '<p data-source-route="native_pdf_layout" '
                                'data-candidate-only="true">'
                                f"{content}</p>"
                            )
            html_pages.append(f'<section data-page="{number}" data-route="{route}">{body}</section>')
        html_value = "<!doctype html><meta charset=\"utf-8\"><article>" + "<hr>".join(html_pages) + "</article>\n"
        (raw_dir / f"{source.stem}.html").write_text(html_value, encoding="utf-8", newline="\n")
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=markdown_path,
            structured_path=structured_path,
            elapsed_seconds=time.monotonic() - started,
            command=["python-library", "native-pdf-layout", "rapidocr", "onnxruntime", "cpu"],
        )
