from __future__ import annotations

import ctypes
import hashlib
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


def _dereference(value: Any) -> Any:
    try:
        return value.get_object()
    except Exception:
        return value


def _portable_value(value: Any) -> Any:
    value = _dereference(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_portable_value(item) for item in value]
    return str(value)


def _portable_rect(value: Any) -> list[float] | None:
    value = _dereference(value)
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        return [float(item) for item in value]
    except (TypeError, ValueError):
        return None


def _embedded_file_metadata(file_spec: Any) -> dict[str, Any] | None:
    file_spec = _dereference(file_spec)
    if not isinstance(file_spec, dict):
        return None
    metadata: dict[str, Any] = {
        "file_name": str(file_spec.get("/UF") or file_spec.get("/F") or ""),
        "description": str(file_spec.get("/Desc") or ""),
    }
    embedded = _dereference(file_spec.get("/EF") or {})
    stream = None
    if isinstance(embedded, dict):
        stream = _dereference(embedded.get("/UF") or embedded.get("/F"))
    try:
        payload = stream.get_data() if stream is not None else b""
    except Exception:
        payload = b""
    if payload:
        metadata["bytes"] = len(payload)
        metadata["sha256"] = hashlib.sha256(payload).hexdigest()
    return metadata


def extract_portable_pdf_structure(source: Path) -> dict[str, Any]:
    """Extract portable PDF object metadata that PDFium does not expose.

    This layer preserves object presence and deterministic values. It does not
    claim that annotations, form appearances, XFA behavior or tag semantics
    have been rendered or interpreted correctly.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        return {"status": "UNAVAILABLE", "pages": [], "error": repr(exc)}
    try:
        reader = PdfReader(str(source), strict=False)
        pages: list[dict[str, Any]] = []
        attachments: list[dict[str, Any]] = []
        for page_index, page in enumerate(reader.pages, 1):
            annotations: list[dict[str, Any]] = []
            for reference in page.get("/Annots") or []:
                annotation = _dereference(reference)
                if not isinstance(annotation, dict):
                    continue
                subtype = str(annotation.get("/Subtype") or "unknown")
                if subtype == "/Widget":
                    continue
                action = _dereference(annotation.get("/A") or {})
                target = ""
                action_type = ""
                if isinstance(action, dict):
                    action_type = str(action.get("/S") or "")
                    target = str(
                        action.get("/URI")
                        or action.get("/F")
                        or action.get("/D")
                        or ""
                    )
                item: dict[str, Any] = {
                    "subtype": subtype,
                    "bbox": _portable_rect(annotation.get("/Rect")),
                    "contents": str(annotation.get("/Contents") or ""),
                    "title": str(annotation.get("/T") or ""),
                    "subject": str(annotation.get("/Subj") or ""),
                    "name": str(annotation.get("/NM") or ""),
                    "modified": str(annotation.get("/M") or ""),
                    "flags": int(annotation.get("/F") or 0),
                    "color": _portable_value(annotation.get("/C")),
                    "action_type": action_type,
                    "target": target,
                }
                attachment = _embedded_file_metadata(annotation.get("/FS"))
                if attachment is not None:
                    item["file_attachment"] = attachment
                    attachments.append(
                        {"page": page_index, "annotation_name": item["name"], **attachment}
                    )
                annotations.append(item)
            pages.append({"page": page_index, "annotations": annotations})

        try:
            raw_fields = reader.get_fields() or {}
        except Exception:
            raw_fields = {}
        fields: list[dict[str, Any]] = []
        for name, raw_field in sorted(raw_fields.items(), key=lambda pair: str(pair[0])):
            field = _dereference(raw_field)
            if not isinstance(field, dict):
                continue
            fields.append(
                {
                    "name": str(name),
                    "field_type": str(field.get("/FT") or ""),
                    "value": _portable_value(field.get("/V")),
                    "default_value": _portable_value(field.get("/DV")),
                    "alternate_name": str(field.get("/TU") or ""),
                    "mapping_name": str(field.get("/TM") or ""),
                    "flags": int(field.get("/Ff") or 0),
                    "options": _portable_value(field.get("/Opt")),
                    "kids": len(_dereference(field.get("/Kids") or [])),
                }
            )

        root = _dereference(reader.trailer["/Root"])
        acroform = _dereference(root.get("/AcroForm") or {})
        xfa = _dereference(acroform.get("/XFA")) if isinstance(acroform, dict) else None
        xfa_streams = 0
        if isinstance(xfa, (list, tuple)):
            xfa_streams = sum(
                hasattr(_dereference(item), "get_data") for item in xfa
            )
        elif hasattr(xfa, "get_data"):
            xfa_streams = 1
        structure = _dereference(root.get("/StructTreeRoot") or {})
        role_map = _dereference(structure.get("/RoleMap") or {}) if isinstance(structure, dict) else {}
        root_kids = _dereference(structure.get("/K") or []) if isinstance(structure, dict) else []
        if not isinstance(root_kids, (list, tuple)):
            root_kids = [root_kids] if root_kids else []
        mark_info = _dereference(root.get("/MarkInfo") or {})
        return {
            "status": "COMPLETED",
            "pages": pages,
            "acroform": {
                "present": bool(acroform),
                "need_appearances": bool(
                    isinstance(acroform, dict) and acroform.get("/NeedAppearances")
                ),
                "field_count": len(fields),
                "fields": fields,
                "xfa_present": xfa is not None,
                "xfa_streams": xfa_streams,
            },
            "document_structure": {
                "structure_tree_present": bool(structure),
                "marked": bool(
                    isinstance(mark_info, dict) and mark_info.get("/Marked")
                ),
                "root_kids": len(root_kids),
                "role_map": {
                    str(key): str(value)
                    for key, value in role_map.items()
                }
                if isinstance(role_map, dict)
                else {},
            },
            "attachments": attachments,
            "summary": {
                "annotations": sum(len(page["annotations"]) for page in pages),
                "canonical_form_fields": len(fields),
                "attachments": len(attachments),
                "xfa_present": xfa is not None,
                "structure_tree_present": bool(structure),
            },
            "claim_boundary": (
                "Object presence and values are preserved without claiming visual appearance, "
                "interactive behavior, tag semantics or copy/paste correctness."
            ),
        }
    except Exception as exc:
        return {"status": "FAILED", "pages": [], "error": repr(exc)}


def _wide_bytes(function: Any, *args: Any) -> str:
    length = int(function(*args, None, 0) or 0)
    if length <= 2:
        return ""
    buffer = ctypes.create_string_buffer(length)
    pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ushort))
    written = int(function(*args, pointer, length) or 0)
    used = min(length, written or length)
    return buffer.raw[: max(0, used - 2)].decode("utf-16-le", errors="replace")


def _text_object_value(raw: Any, text_page: Any, pdfium_c: Any) -> str:
    length = int(pdfium_c.FPDFTextObj_GetText(raw, text_page, None, 0) or 0)
    if length <= 2:
        return ""
    buffer = ctypes.create_string_buffer(length)
    pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ushort))
    written = int(
        pdfium_c.FPDFTextObj_GetText(raw, text_page, pointer, length) or 0
    )
    used = min(length, written or length)
    return buffer.raw[: max(0, used - 2)].decode("utf-16-le", errors="replace")


def _font_name(font: Any, pdfium_c: Any) -> str:
    if not font:
        return ""
    length = int(pdfium_c.FPDFFont_GetFontName(font, None, 0) or 0)
    if length <= 1:
        return ""
    buffer = ctypes.create_string_buffer(length)
    pdfium_c.FPDFFont_GetFontName(font, buffer, length)
    return buffer.value.decode("utf-8", errors="replace")


def _uri(document: Any, action: Any, pdfium_c: Any) -> str:
    if not action or pdfium_c.FPDFAction_GetType(action) != pdfium_c.PDFACTION_URI:
        return ""
    length = int(
        pdfium_c.FPDFAction_GetURIPath(document, action, None, 0) or 0
    )
    if length <= 1:
        return ""
    buffer = ctypes.create_string_buffer(length)
    written = int(
        pdfium_c.FPDFAction_GetURIPath(document, action, buffer, length) or 0
    )
    return buffer.raw[: max(0, written - 1)].decode("utf-8", errors="replace")


def _rect(annotation: Any, pdfium_c: Any) -> list[float] | None:
    value = pdfium_c.FS_RECTF()
    if not pdfium_c.FPDFAnnot_GetRect(annotation, value):
        return None
    return [float(value.left), float(value.bottom), float(value.right), float(value.top)]


def _object_color(raw: Any, pdfium_c: Any) -> list[int] | None:
    values = [ctypes.c_uint() for _ in range(4)]
    if not pdfium_c.FPDFPageObj_GetFillColor(raw, *values):
        return None
    return [value.value for value in values]


def _is_off_page(bbox: list[float], page_width: float, page_height: float) -> bool:
    left, bottom, right, top = bbox
    return right <= 0 or top <= 0 or left >= page_width or bottom >= page_height


def _style_names(item: dict[str, Any]) -> list[str]:
    styles: list[str] = []
    font_name = str(item.get("font_name") or "").casefold()
    flags = int(item.get("font_flags") or 0)
    weight = int(item.get("font_weight") or 0)
    color = item.get("fill_color")
    if weight >= 600 or "bold" in font_name or flags & 262144:
        styles.append("bold")
    if flags & 64 or "italic" in font_name or "oblique" in font_name:
        styles.append("italic")
    if (
        isinstance(color, list)
        and len(color) == 4
        and color[0] >= 128
        and color[0] > color[1] * 1.5
        and color[0] > color[2] * 1.5
    ):
        styles.append("red")
    return styles


def _classify_script_position(text_objects: list[dict[str, Any]]) -> None:
    for item in text_objects:
        bbox = item["bbox"]
        text = str(item.get("text") or "").strip()
        height = max(0.0, float(bbox[3]) - float(bbox[1]))
        # Script inference must be precision-first: transformed/scanned PDFs often
        # expose ordinary short words at inconsistent object heights.  Numeric
        # indices are the only class for which geometry alone is sufficiently
        # reliable; letter scripts need a separate math-context classifier.
        if not text or len(text) > 4 or not text.isdecimal():
            continue
        candidates = []
        for other in text_objects:
            if other is item:
                continue
            other_bbox = other["bbox"]
            other_height = max(
                0.0, float(other_bbox[3]) - float(other_bbox[1])
            )
            horizontal_gap = min(
                abs(bbox[0] - other_bbox[2]),
                abs(other_bbox[0] - bbox[2]),
            )
            if (
                height > 0
                and other_height >= height * 1.25
                and horizontal_gap <= max(12.0, other_height * 2)
                and abs((bbox[1] + bbox[3]) / 2 - (other_bbox[1] + other_bbox[3]) / 2)
                <= max(12.0, other_height * 2)
            ):
                candidates.append(other)
        if not candidates:
            continue
        neighbor = min(
            candidates,
            key=lambda other: min(
                abs(bbox[0] - other["bbox"][2]),
                abs(other["bbox"][0] - bbox[2]),
            ),
        )
        delta = bbox[1] - neighbor["bbox"][1]
        if delta >= 2:
            item["styles"].append("superscript")
        elif delta <= -2:
            item["styles"].append("subscript")


def _classify_underlines(
    text_objects: list[dict[str, Any]],
    horizontal_lines: list[list[float]],
) -> None:
    for item in text_objects:
        left, bottom, right, _ = item["bbox"]
        for line_left, line_bottom, line_right, line_top in horizontal_lines:
            line_y = (line_bottom + line_top) / 2
            overlap = min(right, line_right) - max(left, line_left)
            if overlap >= max(3.0, (right - left) * 0.5) and bottom - 3 <= line_y <= bottom + 2:
                item["styles"].append("underline")
                break


def extract_pdf_object_layer(source: Path) -> dict[str, Any]:
    if source.suffix.casefold() != ".pdf":
        return {"status": "NOT_PDF", "pages": []}
    portable = extract_portable_pdf_structure(source)
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as pdfium_c
    except ImportError as exc:
        return {
            "status": "UNAVAILABLE",
            "pages": portable.get("pages") or [],
            "error": repr(exc),
            "portable_structure": portable,
        }

    pages: list[dict[str, Any]] = []
    try:
        document = pdfium.PdfDocument(str(source))
        try:
            if document.get_formtype() != pdfium_c.FORMTYPE_NONE:
                document.init_forms()
            for page_index in range(len(document)):
                page = document.get_page(page_index)
                text_page = page.get_textpage()
                text_objects: list[dict[str, Any]] = []
                horizontal_lines: list[list[float]] = []
                try:
                    page_width, page_height = page.get_size()
                    for pdf_object in page.get_objects(max_depth=4):
                        bbox = [float(value) for value in pdf_object.get_pos()]
                        if pdf_object.type == pdfium_c.FPDF_PAGEOBJ_PATH:
                            if bbox[2] - bbox[0] >= 3 and bbox[3] - bbox[1] <= 2:
                                horizontal_lines.append(bbox)
                            continue
                        if pdf_object.type != pdfium_c.FPDF_PAGEOBJ_TEXT:
                            continue
                        text = _text_object_value(
                            pdf_object.raw, text_page.raw, pdfium_c
                        ).strip()
                        if not text:
                            continue
                        font_size = ctypes.c_float()
                        pdfium_c.FPDFTextObj_GetFontSize(
                            pdf_object.raw, font_size
                        )
                        font = pdfium_c.FPDFTextObj_GetFont(pdf_object.raw)
                        fill_color = _object_color(pdf_object.raw, pdfium_c)
                        render_mode = int(
                            pdfium_c.FPDFTextObj_GetTextRenderMode(
                                pdf_object.raw
                            )
                        )
                        item = {
                            "text": text,
                            "bbox": bbox,
                            "font_name": _font_name(font, pdfium_c),
                            "font_size": float(font_size.value),
                            "font_flags": int(pdfium_c.FPDFFont_GetFlags(font))
                            if font
                            else 0,
                            "font_weight": int(pdfium_c.FPDFFont_GetWeight(font))
                            if font
                            else 0,
                            "fill_color": fill_color,
                            "render_mode": render_mode,
                            "off_page": _is_off_page(
                                bbox, page_width, page_height
                            ),
                        }
                        item["styles"] = _style_names(item)
                        alpha = fill_color[3] if fill_color else 255
                        rgb = fill_color[:3] if fill_color else []
                        item["visibility_candidate"] = (
                            "off_page"
                            if item["off_page"]
                            else "invisible_render_mode"
                            if render_mode == pdfium_c.FPDF_TEXTRENDERMODE_INVISIBLE
                            else "transparent"
                            if alpha <= 8
                            else "near_white"
                            if rgb and min(rgb) >= 248
                            else None
                        )
                        text_objects.append(item)
                    _classify_script_position(text_objects)
                    _classify_underlines(text_objects, horizontal_lines)

                    links: list[dict[str, Any]] = []
                    form_fields: list[dict[str, Any]] = []
                    count = max(0, int(pdfium_c.FPDFPage_GetAnnotCount(page.raw)))
                    for annotation_index in range(count):
                        annotation = pdfium_c.FPDFPage_GetAnnot(
                            page.raw, annotation_index
                        )
                        if not annotation:
                            continue
                        try:
                            subtype = int(pdfium_c.FPDFAnnot_GetSubtype(annotation))
                            bbox = _rect(annotation, pdfium_c)
                            if subtype == pdfium_c.FPDF_ANNOT_LINK:
                                link = pdfium_c.FPDFAnnot_GetLink(annotation)
                                action = (
                                    pdfium_c.FPDFLink_GetAction(link) if link else None
                                )
                                target = _uri(document.raw, action, pdfium_c)
                                if bbox and target:
                                    text = text_page.get_text_bounded(*bbox).strip()
                                    links.append(
                                        {
                                            "text": " ".join(text.split()),
                                            "target": target,
                                            "bbox": bbox,
                                        }
                                    )
                            elif (
                                subtype == pdfium_c.FPDF_ANNOT_WIDGET
                                and document.formenv
                            ):
                                name = _wide_bytes(
                                    pdfium_c.FPDFAnnot_GetFormFieldName,
                                    document.formenv.raw,
                                    annotation,
                                )
                                value = _wide_bytes(
                                    pdfium_c.FPDFAnnot_GetFormFieldValue,
                                    document.formenv.raw,
                                    annotation,
                                )
                                field_type = int(
                                    pdfium_c.FPDFAnnot_GetFormFieldType(
                                        document.formenv.raw, annotation
                                    )
                                )
                                if name and bbox:
                                    form_fields.append(
                                        {
                                            "name": name,
                                            "value": (
                                                value.casefold()
                                                not in {"", "off", "false", "0", "no"}
                                                if field_type
                                                == pdfium_c.FPDF_FORMFIELD_CHECKBOX
                                                else value
                                            ),
                                            "type": (
                                                "checkbox"
                                                if field_type
                                                == pdfium_c.FPDF_FORMFIELD_CHECKBOX
                                                else "text"
                                                if field_type
                                                == pdfium_c.FPDF_FORMFIELD_TEXTFIELD
                                                else f"pdfium-{field_type}"
                                            ),
                                            "bbox": bbox,
                                        }
                                    )
                        finally:
                            pdfium_c.FPDFPage_CloseAnnot(annotation)
                    pages.append(
                        {
                            "page": page_index + 1,
                            "width": float(page_width),
                            "height": float(page_height),
                            "text_objects": text_objects,
                            "horizontal_lines": horizontal_lines,
                            "links": links,
                            "form_fields": form_fields,
                        }
                    )
                finally:
                    text_page.close()
                    page.close()
        finally:
            document.close()
    except Exception as exc:
        return {"status": "FAILED", "pages": [], "error": repr(exc)}
    portable_pages = {
        int(page.get("page") or 0): page
        for page in portable.get("pages") or []
        if isinstance(page, dict)
    }
    for page in pages:
        portable_page = portable_pages.get(int(page["page"])) or {}
        page["annotations"] = list(portable_page.get("annotations") or [])
    portable_summary = portable.get("summary") or {}
    return {
        "status": "COMPLETED",
        "pages": pages,
        "portable_structure_status": portable.get("status"),
        "acroform": portable.get("acroform") or {},
        "document_structure": portable.get("document_structure") or {},
        "attachments": portable.get("attachments") or [],
        "claim_boundary": portable.get("claim_boundary") or "",
        "summary": {
            "pages": len(pages),
            "text_objects": sum(len(page["text_objects"]) for page in pages),
            "links": sum(len(page["links"]) for page in pages),
            "form_fields": sum(len(page["form_fields"]) for page in pages),
            "annotations": int(portable_summary.get("annotations") or 0),
            "canonical_form_fields": int(
                portable_summary.get("canonical_form_fields") or 0
            ),
            "attachments": int(portable_summary.get("attachments") or 0),
            "xfa_present": bool(portable_summary.get("xfa_present")),
            "structure_tree_present": bool(
                portable_summary.get("structure_tree_present")
            ),
            "visibility_candidates": sum(
                bool(item.get("visibility_candidate"))
                for page in pages
                for item in page["text_objects"]
            ),
        },
    }


def bbox_overlap(first: Iterable[float], second: Iterable[float]) -> float:
    a = list(first)
    b = list(second)
    if len(a) != 4 or len(b) != 4:
        return 0.0
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height


def objects_by_page(layer: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        int(page["page"]): page
        for page in layer.get("pages") or []
        if isinstance(page, dict) and page.get("page")
    }


def blocks_by_page(blocks: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for block in blocks:
        result[int(block.get("page") or 1)].append(block)
    return result


def _rich_markdown(spans: list[dict[str, Any]]) -> str:
    values: list[str] = []
    for span in spans:
        value = str(span.get("text") or "")
        styles = set(span.get("styles") or [])
        if "bold" in styles:
            value = f"**{value}**"
        if "italic" in styles:
            value = f"*{value}*"
        if "red" in styles:
            value = f'<span style="color:{span.get("color") or "#c00000"}">{value}</span>'
        if "subscript" in styles:
            value = f"<sub>{value}</sub>"
        if "superscript" in styles:
            value = f"<sup>{value}</sup>"
        if "underline" in styles:
            value = f"<u>{value}</u>"
        values.append(value)
    return " ".join(values)


def _block_object_matches(
    block: dict[str, Any],
    text_objects: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    bbox = block.get("bbox")
    if not isinstance(bbox, list):
        return []
    value = " ".join(str(block.get("text") or "").split()).casefold()
    matches = []
    for item in text_objects:
        text = " ".join(str(item.get("text") or "").split())
        item_bbox = item.get("bbox")
        if (
            text
            and isinstance(item_bbox, list)
            and bbox_overlap(bbox, item_bbox) > 0
            and (text.casefold() in value or value in text.casefold())
        ):
            matches.append(item)
    return matches


def _overlapping_text_objects(
    block: dict[str, Any],
    text_objects: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    bbox = block.get("bbox")
    if not isinstance(bbox, list):
        return []
    return [
        item
        for item in text_objects
        if isinstance(item.get("bbox"), list)
        and bbox_overlap(bbox, item["bbox"]) > 0
        and not item.get("visibility_candidate")
        and str(item.get("text") or "").strip()
    ]


def _logical_rtl(value: str) -> str | None:
    text = " ".join(value.split())
    rtl_count = sum(
        "\u0590" <= character <= "\u08ff"
        or "\ufb1d" <= character <= "\ufdff"
        or "\ufe70" <= character <= "\ufeff"
        for character in text
    )
    letters = sum(character.isalpha() for character in text)
    if not text or not letters or rtl_count / letters < 0.8:
        return None
    has_presentation_forms = any(
        "\ufb1d" <= character <= "\ufdff"
        or "\ufe70" <= character <= "\ufeff"
        for character in text
    )
    starts_with_terminal = text[0] in ".!?؟؛،"
    if not has_presentation_forms and not starts_with_terminal:
        return None
    logical = unicodedata.normalize("NFKC", text[::-1])
    return logical if logical != text else None


def _region_is_blank(
    image: Any,
    bbox: list[float],
    *,
    page_height: float,
    scale: float,
) -> bool:
    width, height = image.size
    left = max(0, math.floor(bbox[0] * scale) - 1)
    right = min(width, math.ceil(bbox[2] * scale) + 1)
    top = max(0, math.floor((page_height - bbox[3]) * scale) - 1)
    bottom = min(height, math.ceil((page_height - bbox[1]) * scale) + 1)
    if left >= right or top >= bottom:
        return True
    extrema = image.convert("RGB").crop((left, top, right, bottom)).getextrema()
    return all(channel[0] >= 248 for channel in extrema)


def _suppress_visually_blank_blocks(
    source: Path,
    blocks: list[dict[str, Any]],
    page_layers: dict[int, dict[str, Any]],
) -> int:
    candidates: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for block in blocks:
        if block.get("type") not in {"paragraph", "heading", "list", "quote"}:
            continue
        page = int(block.get("page") or 1)
        layer = page_layers.get(page)
        if not layer:
            continue
        matches = _block_object_matches(block, layer.get("text_objects") or [])
        if matches and all(item.get("visibility_candidate") for item in matches):
            candidates[page].append(block)
    if not candidates:
        return 0
    import pypdfium2 as pdfium

    suppressed = 0
    document = pdfium.PdfDocument(str(source))
    try:
        for page_number, page_blocks in candidates.items():
            page = document.get_page(page_number - 1)
            try:
                scale = 2.0
                image = page.render(scale=scale, may_draw_forms=True).to_pil()
                page_height = float(page.get_height())
                for block in page_blocks:
                    bbox = block.get("bbox")
                    if isinstance(bbox, list) and _region_is_blank(
                        image,
                        bbox,
                        page_height=page_height,
                        scale=scale,
                    ):
                        block["suppressed"] = True
                        block["suppression_reason"] = (
                            "pdf-object-layer-visually-blank-text"
                        )
                        block["provenance"]["visibility_verification"] = (
                            "pdfium-object-style+2x-pixel-blank"
                        )
                        suppressed += 1
            finally:
                page.close()
    finally:
        document.close()
    return suppressed


def apply_pdf_object_layer(
    source: Path,
    blocks: list[dict[str, Any]],
    layer: dict[str, Any],
) -> dict[str, Any]:
    if layer.get("status") != "COMPLETED":
        return {
            "status": layer.get("status") or "UNAVAILABLE",
            "error": layer.get("error"),
            "links_enriched": 0,
            "styled_blocks_enriched": 0,
            "form_fields_added": 0,
            "visually_blank_blocks_suppressed": 0,
        }
    pages = objects_by_page(layer)
    links_enriched = 0
    styled_blocks_enriched = 0
    native_spacing_reconstructions = 0
    rtl_logical_reconstructions = 0
    for block in blocks:
        page = int(block.get("page") or 1)
        page_layer = pages.get(page)
        bbox = block.get("bbox")
        if not page_layer or not isinstance(bbox, list):
            continue
        block_text = str(block.get("text") or "")
        source_objects = _overlapping_text_objects(
            block, page_layer.get("text_objects") or []
        )
        source_text = " ".join(
            " ".join(str(item.get("text") or "").split())
            for item in source_objects
        ).strip()
        if (
            source_text
            and re.sub(r"\s+", "", source_text).casefold()
            == re.sub(r"\s+", "", block_text).casefold()
            and source_text != block_text
        ):
            block_text = source_text
            block["text"] = source_text
            block["markdown"] = source_text
            block["provenance"]["text_spacing_source"] = "pdf-text-objects"
            native_spacing_reconstructions += 1
        logical_rtl = _logical_rtl(block_text)
        if logical_rtl is not None:
            block_text = logical_rtl
            block["text"] = logical_rtl
            block["markdown"] = logical_rtl
            block["provenance"]["rtl_normalization"] = (
                "visual-order-to-logical-order+nfkc"
            )
            rtl_logical_reconstructions += 1
        for link in page_layer.get("links") or []:
            link_bbox = link.get("bbox")
            link_text = str(link.get("text") or "")
            target = str(link.get("target") or "")
            if (
                isinstance(link_bbox, list)
                and bbox_overlap(bbox, link_bbox) > 0
                and target
                and (link_text in block_text or target in block_text)
            ):
                visible = link_text or block_text
                block["link"] = {"text": visible, "target": target}
                block["markdown"] = (
                    block_text.replace(visible, f"[{visible}]({target})")
                    if visible in block_text
                    else f"[{block_text}]({target})"
                )
                block["provenance"]["link_source"] = "pdf-uri-annotation"
                links_enriched += 1
                break

        matches = _block_object_matches(
            block, page_layer.get("text_objects") or []
        )
        interesting = {
            style
            for item in matches
            for style in item.get("styles") or []
            if style
            in {
                "bold",
                "italic",
                "red",
                "subscript",
                "superscript",
                "underline",
            }
        }
        if interesting and (
            len(matches) > 1
            or interesting & {"red", "subscript", "superscript", "underline"}
        ):
            ordered = sorted(
                matches,
                key=lambda item: float(item["bbox"][0]),
            )
            centers = [
                (float(item["bbox"][1]) + float(item["bbox"][3])) / 2
                for item in ordered
            ]
            heights = sorted(
                float(item["bbox"][3]) - float(item["bbox"][1])
                for item in ordered
            )
            median_height = heights[len(heights) // 2] if heights else 0
            single_line = (
                not centers
                or max(centers) - min(centers)
                <= max(12.0, median_height * 2)
            )
            ordered_source_text = " ".join(
                " ".join(str(item.get("text") or "").split())
                for item in ordered
            ).strip()
            source_matches_block = (
                re.sub(r"\s+", "", ordered_source_text).casefold()
                == re.sub(r"\s+", "", block_text).casefold()
            )
            if not single_line or not source_matches_block:
                continue
            spans = []
            for item in ordered:
                color = item.get("fill_color")
                spans.append(
                    {
                        "text": " ".join(str(item["text"]).split()),
                        "styles": list(dict.fromkeys(item.get("styles") or [])),
                        "color": (
                            "#" + "".join(f"{int(value):02x}" for value in color[:3])
                            if isinstance(color, list) and len(color) == 4
                            else None
                        ),
                        "bbox": item["bbox"],
                    }
                )
            block["rich_spans"] = spans
            block["text"] = " ".join(span["text"] for span in spans)
            block["markdown"] = _rich_markdown(spans)
            block["provenance"]["style_source"] = "pdf-text-objects"
            styled_blocks_enriched += 1

    page_blocks = blocks_by_page(blocks)
    additions_by_anchor: dict[str, list[dict[str, Any]]] = defaultdict(list)
    form_fields_added = 0
    canonical_form_fields_added = 0
    annotation_blocks_added = 0
    for page_number, page_layer in pages.items():
        candidates = page_blocks.get(page_number) or []
        for index, field in enumerate(page_layer.get("form_fields") or [], 1):
            bbox = field.get("bbox")
            if not isinstance(bbox, list):
                continue
            anchor = min(
                candidates,
                key=lambda block: abs(
                    ((block.get("bbox") or [0, 0, 0, 0])[1]) - bbox[1]
                ),
                default=None,
            )
            name = str(field.get("name") or f"field-{index}")
            safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")
            value = field.get("value")
            field_type = str(field.get("type") or "text")
            text_value = (
                f"{name}: {'true' if value else 'false'}"
                if isinstance(value, bool)
                else f"{name}: {value}"
            )
            provenance = anchor.get("provenance") or {} if anchor else {}
            anchor_key = str(anchor["id"]) if anchor else "__tail__"
            additions_by_anchor[anchor_key].append(
                {
                    "id": f"p{page_number}-form-{safe_name or 'field'}-{index}",
                    "type": "paragraph",
                    "page": page_number,
                    "reading_order": 0,
                    "confidence": 1.0,
                    "confidence_source": "derived",
                    "bbox": bbox,
                    "text": text_value,
                    "markdown": text_value,
                    "semantic_role": "form_field",
                    "form_field": {
                        "name": name,
                        "value": value,
                        "type": field_type,
                    },
                    "provenance": {
                        "framework": provenance.get("framework", "pdfium"),
                        "framework_version": provenance.get(
                            "framework_version", "object-layer"
                        ),
                        "mode": provenance.get("mode", "object-layer"),
                        "page": page_number,
                        "field_source": "pdf-acroform-widget",
                        "coord_origin": "bottom-left",
                    },
                }
            )
            form_fields_added += 1
        for index, annotation in enumerate(page_layer.get("annotations") or [], 1):
            if not isinstance(annotation, dict):
                continue
            attachment = annotation.get("file_attachment")
            attachment_name = (
                str(attachment.get("file_name") or "")
                if isinstance(attachment, dict)
                else ""
            )
            visible_text = str(
                annotation.get("contents")
                or annotation.get("subject")
                or annotation.get("title")
                or attachment_name
                or annotation.get("target")
                or ""
            ).strip()
            if not visible_text:
                continue
            bbox = annotation.get("bbox")
            if not isinstance(bbox, list):
                bbox = None
            anchor = min(
                candidates,
                key=lambda block: abs(
                    ((block.get("bbox") or [0, 0, 0, 0])[1])
                    - ((bbox or [0, 0, 0, 0])[1])
                ),
                default=None,
            )
            subtype = str(annotation.get("subtype") or "annotation").lstrip("/")
            safe_subtype = re.sub(r"[^A-Za-z0-9_.-]+", "-", subtype).strip("-")
            provenance = anchor.get("provenance") if anchor else {}
            block = {
                "id": f"p{page_number}-annotation-{safe_subtype}-{index}",
                "type": "paragraph",
                "page": page_number,
                "reading_order": 0,
                "confidence": 1.0,
                "confidence_source": "derived",
                "bbox": bbox,
                "text": visible_text,
                "markdown": visible_text,
                "semantic_role": "pdf_annotation",
                "pdf_annotation": annotation,
                "provenance": {
                    "framework": (provenance or {}).get("framework", "pypdf"),
                    "framework_version": (provenance or {}).get(
                        "framework_version", "object-layer"
                    ),
                    "mode": (provenance or {}).get("mode", "object-layer"),
                    "page": page_number,
                    "annotation_source": "pdf-annotation-dictionary",
                    "coord_origin": "bottom-left",
                },
            }
            if anchor is None:
                additions_by_anchor["__tail__"].append(block)
            else:
                additions_by_anchor[str(anchor["id"])].append(block)
            annotation_blocks_added += 1

    existing_form_blocks = [
        item
        for item in [
            *blocks,
            *(addition for values in additions_by_anchor.values() for addition in values),
        ]
        if isinstance(item.get("form_field"), dict)
    ]
    canonical_fields = (layer.get("acroform") or {}).get("fields") or []
    for index, field in enumerate(canonical_fields, 1):
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or f"canonical-field-{index}")
        field_type = str(field.get("field_type") or "")
        value = field.get("value")
        if value in (None, "", "/Off", "Off"):
            continue
        if field_type == "/Sig" or isinstance(value, dict):
            display_value = "signed"
            portable_value: Any = {"signature_present": True}
        elif isinstance(value, list):
            display_value = ", ".join(str(item) for item in value)
            portable_value = value
        else:
            display_value = str(value)
            portable_value = value
        existing = next(
            (
                item
                for item in existing_form_blocks
                if str(item.get("form_field", {}).get("name") or "") == name
            ),
            None,
        )
        text_value = f"{name}: {display_value}"
        if existing is not None:
            existing["text"] = text_value
            existing["markdown"] = text_value
            existing["form_field"]["value"] = portable_value
            existing["form_field"]["canonical_value_preserved"] = True
            existing["provenance"]["canonical_field_source"] = "pypdf-acroform-tree"
            continue
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")
        block = {
            "id": f"p1-canonical-form-{safe_name or 'field'}-{index}",
            "type": "paragraph",
            "page": 1,
            "reading_order": 0,
            "confidence": 1.0,
            "confidence_source": "derived",
            "bbox": None,
            "text": text_value,
            "markdown": text_value,
            "semantic_role": "signature_field" if field_type == "/Sig" else "form_field",
            "form_field": {
                "name": name,
                "value": portable_value,
                "type": field_type or "canonical",
                "canonical_value_preserved": True,
            },
            "provenance": {
                "framework": "pypdf",
                "framework_version": "object-layer",
                "mode": "canonical-acroform-tree",
                "page": 1,
                "field_source": "pypdf-acroform-tree",
                "coord_origin": "unavailable",
            },
        }
        additions_by_anchor["__tail__"].append(block)
        existing_form_blocks.append(block)
        canonical_form_fields_added += 1
    if additions_by_anchor:
        merged: list[dict[str, Any]] = []
        for block in blocks:
            merged.append(block)
            merged.extend(additions_by_anchor.get(str(block["id"]), []))
        merged.extend(additions_by_anchor.get("__tail__", []))
        blocks[:] = merged

    suppressed = _suppress_visually_blank_blocks(source, blocks, pages)
    for reading_order, block in enumerate(blocks):
        block["reading_order"] = reading_order
    return {
        "status": "COMPLETED",
        **(layer.get("summary") or {}),
        "links_enriched": links_enriched,
        "styled_blocks_enriched": styled_blocks_enriched,
        "native_spacing_reconstructions": native_spacing_reconstructions,
        "rtl_logical_reconstructions": rtl_logical_reconstructions,
        "form_fields_added": form_fields_added,
        "canonical_form_fields_added": canonical_form_fields_added,
        "annotation_blocks_added": annotation_blocks_added,
        "visually_blank_blocks_suppressed": suppressed,
        "acroform": layer.get("acroform") or {},
        "document_structure": layer.get("document_structure") or {},
        "attachments": layer.get("attachments") or [],
        "annotations": [
            {
                "page": int(page.get("page") or 0),
                "items": page.get("annotations") or [],
            }
            for page in layer.get("pages") or []
            if isinstance(page, dict) and page.get("annotations")
        ],
        "claim_boundary": layer.get("claim_boundary") or "",
        "policy": (
            "URI links, AcroForm widget values, textual annotation facts, "
            "text-object styles, and pixel-confirmed blank text regions are applied. "
            "XFA behavior and structure-tree semantics remain preserved metadata only."
        ),
    }
