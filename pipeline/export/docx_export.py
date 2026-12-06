"""Deterministic, dependency-free DOCX export for the unified document graph.

The exporter is intentionally conservative.  It preserves text, tables,
images, and source LaTeX as editable Word content, while recording review and
fidelity boundaries in OOXML metadata.  It does not claim that Word's layout
engine is a pixel-perfect PDF renderer or that LaTeX text is native OMML.
"""

from __future__ import annotations

import html
import mimetypes
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC = "http://purl.org/dc/elements/1.1/"
DCTERMS = "http://purl.org/dc/terms/"
XSI = "http://www.w3.org/2001/XMLSchema-instance"

ET.register_namespace("w", W)
ET.register_namespace("r", R)
ET.register_namespace("wp", WP)
ET.register_namespace("a", A)
ET.register_namespace("pic", PIC)
ET.register_namespace("m", "http://schemas.openxmlformats.org/officeDocument/2006/math")
ET.register_namespace("pr", "http://schemas.openxmlformats.org/package/2006/metadata/core-properties")
ET.register_namespace("dc", DC)
ET.register_namespace("dcterms", DCTERMS)
ET.register_namespace("xsi", XSI)

EMU_PER_INCH = 914400
PAGE_WIDTH_DXA = 12240
PAGE_HEIGHT_DXA = 15840
MARGIN_DXA = 1440
CONTENT_WIDTH_DXA = 9360
TABLE_INDENT_DXA = 120


def _q(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


def _attr(namespace: str, name: str) -> str:
    return _q(namespace, name)


def _add(parent: ET.Element, namespace: str, tag_name: str, **attrs: str) -> ET.Element:
    return ET.SubElement(parent, _q(namespace, tag_name), attrs)


def _set_text(parent: ET.Element, value: object) -> None:
    text = str(value or "")
    node = _add(parent, W, "t")
    if text[:1].isspace() or text[-1:].isspace():
        node.set(_attr("http://www.w3.org/XML/1998/namespace", "space"), "preserve")
    node.text = text


def _add_run(
    paragraph: ET.Element,
    value: object,
    *,
    bold: bool = False,
    italic: bool = False,
    font: str | None = None,
    size_half_points: int | None = None,
    color: str | None = None,
    hidden: bool = False,
) -> ET.Element:
    run = _add(paragraph, W, "r")
    properties = _add(run, W, "rPr")
    if font:
        fonts = _add(properties, W, "rFonts")
        for name in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(_attr(W, name), font)
    if bold:
        _add(properties, W, "b")
    if italic:
        _add(properties, W, "i")
    if size_half_points:
        _add(properties, W, "sz", **{"val": str(size_half_points)})
        _add(properties, W, "szCs", **{"val": str(size_half_points)})
    if color:
        _add(properties, W, "color", **{"val": color})
    if hidden:
        _add(properties, W, "vanish")
    _set_text(run, value)
    return run


def _add_break(paragraph: ET.Element) -> None:
    run = _add(paragraph, W, "r")
    _add(run, W, "br")


def _paragraph_properties(
    paragraph: ET.Element,
    *,
    style: str | None = None,
    before: int = 0,
    after: int = 120,
    line: int = 276,
    num_id: int | None = None,
    review: bool = False,
) -> ET.Element:
    properties = _add(paragraph, W, "pPr")
    if style:
        _add(properties, W, "pStyle", **{"val": style})
    _add(
        properties,
        W,
        "spacing",
        **{"before": str(before), "after": str(after), "line": str(line), "lineRule": "auto"},
    )
    if num_id is not None:
        numbering = _add(properties, W, "numPr")
        _add(numbering, W, "ilvl", **{"val": "0"})
        _add(numbering, W, "numId", **{"val": str(num_id)})
    if review:
        _add(properties, W, "shd", **{"val": "clear", "fill": "FFF2CC"})
    return properties


def _paragraph(
    text: object = "",
    *,
    style: str | None = None,
    bold: bool = False,
    italic: bool = False,
    font: str | None = None,
    size_half_points: int | None = None,
    review: bool = False,
    num_id: int | None = None,
) -> ET.Element:
    paragraph = ET.Element(_q(W, "p"))
    _paragraph_properties(
        paragraph,
        style=style,
        review=review,
        num_id=num_id,
    )
    _add_run(
        paragraph,
        text,
        bold=bold,
        italic=italic,
        font=font,
        size_half_points=size_half_points,
    )
    if review:
        _add_run(paragraph, "[FALCONEST_REVIEW_REQUIRED]", hidden=True)
    return paragraph


def _paragraph_with_spans(block: dict[str, Any]) -> ET.Element:
    paragraph = ET.Element(_q(W, "p"))
    _paragraph_properties(paragraph, review=bool(block.get("requires_review")))
    spans = block.get("rich_spans")
    if not isinstance(spans, list) or not spans:
        _add_run(paragraph, block.get("text") or block.get("markdown") or "")
    else:
        for span in spans:
            if not isinstance(span, dict):
                continue
            _add_run(
                paragraph,
                span.get("text") or "",
                bold="bold" in set(span.get("styles") or []),
                italic="italic" in set(span.get("styles") or []),
                color=(str(span.get("color") or "") or None),
            )
    if block.get("requires_review"):
        _add_run(paragraph, "[FALCONEST_REVIEW_REQUIRED]", hidden=True)
    return paragraph


def _embed_block_id(node: ET.Element, block_id: str) -> None:
    """Embed a hidden, copy-neutral trace marker in the first paragraph."""
    if not block_id:
        return
    paragraph = node if node.tag == _q(W, "p") else node.find(f".//{{{W}}}p")
    if paragraph is not None:
        _add_run(paragraph, f"[FALCONEST_BLOCK_ID:{block_id}]", hidden=True)


def _resolve_asset(block: dict[str, Any], raw_root: Path) -> Path | None:
    provenance = block.get("provenance")
    candidates: list[str] = []
    if isinstance(provenance, dict):
        candidates.append(str(provenance.get("source_asset") or ""))
    image = block.get("image")
    if isinstance(image, dict):
        candidates.append(str(image.get("asset_ref") or ""))
    fallback = block.get("image_visual_fallback")
    if isinstance(fallback, dict):
        candidates.append(str(fallback.get("source_asset") or ""))
    for value in candidates:
        if not value:
            continue
        candidate = (raw_root / value).resolve()
        root = raw_root.resolve()
        if candidate.is_file() and (candidate == root or root in candidate.parents):
            return candidate
    return None


def _image_dimensions(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception:
        return (1200, 800)


def _image_drawing(
    paragraph: ET.Element,
    path: Path,
    *,
    relationship_id: str,
    doc_pr_id: int,
    alt: str,
) -> None:
    width, height = _image_dimensions(path)
    max_width_emu = int(6.0 * EMU_PER_INCH)
    width_emu = min(max_width_emu, max(1, width) * 9525)
    height_emu = max(1, int(width_emu * max(1, height) / max(1, width)))
    max_height_emu = int(8.5 * EMU_PER_INCH)
    if height_emu > max_height_emu:
        ratio = max_height_emu / height_emu
        width_emu = int(width_emu * ratio)
        height_emu = max_height_emu
    drawing = _add(paragraph, W, "drawing")
    inline = _add(
        drawing,
        WP,
        "inline",
        **{"distT": "0", "distB": "0", "distL": "0", "distR": "0"},
    )
    _add(inline, WP, "extent", **{"cx": str(width_emu), "cy": str(height_emu)})
    doc_pr = _add(inline, WP, "docPr", **{"id": str(doc_pr_id), "name": path.name, "descr": alt})
    _add(inline, WP, "cNvGraphicFramePr")
    graphic = _add(inline, A, "graphic")
    graphic_data = _add(graphic, A, "graphicData", **{"uri": PIC})
    picture = _add(graphic_data, PIC, "pic")
    nonvisual = _add(picture, PIC, "nvPicPr")
    _add(nonvisual, PIC, "cNvPr", **{"id": "0", "name": path.name, "descr": alt})
    _add(nonvisual, PIC, "cNvPicPr")
    blip_fill = _add(picture, PIC, "blipFill")
    _add(blip_fill, A, "blip", **{_attr(R, "embed"): relationship_id})
    stretch = _add(blip_fill, A, "stretch")
    _add(stretch, A, "fillRect")
    shape = _add(picture, PIC, "spPr")
    transform = _add(shape, A, "xfrm")
    _add(transform, A, "off", **{"x": "0", "y": "0"})
    _add(transform, A, "ext", **{"cx": str(width_emu), "cy": str(height_emu)})
    _add(shape, A, "prstGeom", **{"prst": "rect"})


def _table_spans(
    table: dict[str, Any],
) -> tuple[dict[tuple[int, int], dict[str, Any]], dict[tuple[int, int], dict[str, Any]]]:
    spans: dict[tuple[int, int], dict[str, Any]] = {}
    covered: dict[tuple[int, int], dict[str, Any]] = {}
    for raw in table.get("spans", []) if isinstance(table.get("spans"), list) else []:
        if not isinstance(raw, dict):
            continue
        row = int(raw.get("row") or 0)
        column = int(raw.get("column") or 0)
        row_span = max(1, int(raw.get("row_span") or 1))
        column_span = max(1, int(raw.get("column_span") or 1))
        span = {**raw, "row_span": row_span, "column_span": column_span}
        spans[(row, column)] = span
        for row_offset in range(row_span):
            for column_offset in range(column_span):
                position = (row + row_offset, column + column_offset)
                if position != (row, column):
                    covered[position] = {
                        **span,
                        "origin_row": row,
                        "origin_column": column,
                    }
    return spans, covered


def _table_element(block: dict[str, Any]) -> ET.Element:
    table = block.get("table") if isinstance(block.get("table"), dict) else {}
    cells = table.get("cells") if isinstance(table.get("cells"), list) else []
    columns = max((len(row) for row in cells if isinstance(row, list)), default=1)
    widths = [CONTENT_WIDTH_DXA // columns] * columns
    widths[-1] += CONTENT_WIDTH_DXA - sum(widths)
    result = ET.Element(_q(W, "tbl"))
    properties = _add(result, W, "tblPr")
    _add(properties, W, "tblW", **{"w": str(CONTENT_WIDTH_DXA), "type": "dxa"})
    _add(properties, W, "tblInd", **{"w": str(TABLE_INDENT_DXA), "type": "dxa"})
    _add(properties, W, "tblLayout", **{"type": "fixed"})
    borders = _add(properties, W, "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _add(borders, W, edge, **{"val": "single", "sz": "4", "space": "0", "color": "B7C0CC"})
    margins = _add(properties, W, "tblCellMar")
    for side, value in (("top", 80), ("bottom", 80), ("start", 120), ("end", 120)):
        _add(margins, W, side, **{"w": str(value), "type": "dxa"})
    grid = _add(result, W, "tblGrid")
    for width in widths:
        _add(grid, W, "gridCol", **{"w": str(width)})
    spans, covered = _table_spans(table)
    for row_index, row in enumerate(cells):
        if not isinstance(row, list):
            continue
        row_element = _add(result, W, "tr")
        if row_index == 0:
            row_properties = _add(row_element, W, "trPr")
            _add(row_properties, W, "tblHeader")
        for column_index, value in enumerate(row):
            covering_span = covered.get((row_index, column_index))
            if covering_span is not None:
                # Horizontal continuation cells are represented by the
                # origin cell's gridSpan.  Only the origin column needs a
                # vertical-merge continuation cell in later rows.
                if (
                    row_index <= int(covering_span.get("origin_row") or 0)
                    or column_index != int(covering_span.get("origin_column") or 0)
                ):
                    continue
                cell = _add(row_element, W, "tc")
                cell_properties = _add(cell, W, "tcPr")
                column_span = int(covering_span.get("column_span") or 1)
                _add(
                    cell_properties,
                    W,
                    "tcW",
                    **{
                        "w": str(sum(widths[column_index : column_index + column_span])),
                        "type": "dxa",
                    },
                )
                if column_span > 1:
                    _add(cell_properties, W, "gridSpan", **{"val": str(column_span)})
                _add(cell_properties, W, "vMerge", **{"val": "continue"})
                ET.SubElement(cell, _q(W, "p"))
                continue
            cell = _add(row_element, W, "tc")
            cell_properties = _add(cell, W, "tcPr")
            span = spans.get((row_index, column_index))
            column_span = int(span.get("column_span") or 1) if span else 1
            row_span = int(span.get("row_span") or 1) if span else 1
            _add(cell_properties, W, "tcW", **{"w": str(sum(widths[column_index : column_index + column_span])), "type": "dxa"})
            if column_span > 1:
                _add(cell_properties, W, "gridSpan", **{"val": str(column_span)})
            if row_span > 1:
                _add(cell_properties, W, "vMerge", **{"val": "restart"})
            paragraph = ET.SubElement(cell, _q(W, "p"))
            _paragraph_properties(paragraph, after=0, review=bool(block.get("requires_review")))
            text = str(span.get("text") if span and span.get("text") is not None else value or "")
            _add_run(paragraph, text, bold=row_index == 0 or bool(span and span.get("header")))
    return result


def _styles_xml() -> bytes:
    styles = ET.Element(_q(W, "styles"))
    doc_defaults = _add(styles, W, "docDefaults")
    run_defaults = _add(doc_defaults, W, "rPrDefault")
    run_properties = _add(run_defaults, W, "rPr")
    fonts = _add(run_properties, W, "rFonts")
    for name in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(_attr(W, name), "Calibri")
    _add(run_properties, W, "sz", **{"val": "22"})
    _add(run_properties, W, "szCs", **{"val": "22"})
    paragraph_defaults = _add(doc_defaults, W, "pPrDefault")
    _add(paragraph_defaults, W, "pPr")
    styles_data = {
        "Normal": ("paragraph", "Calibri", "22", "000000", "0", "120", "276"),
        "Heading1": ("paragraph", "Calibri", "32", "2E74B5", "320", "160", "276"),
        "Heading2": ("paragraph", "Calibri", "26", "2E74B5", "240", "120", "276"),
        "Heading3": ("paragraph", "Calibri", "24", "1F4D78", "160", "80", "276"),
        "Formula": ("paragraph", "Consolas", "20", "000000", "120", "120", "276"),
        "Caption": ("paragraph", "Calibri", "20", "555555", "80", "80", "276"),
    }
    for style_id, (style_type, font, size, color, before, after, line) in styles_data.items():
        style = _add(styles, W, "style", **{"type": style_type, "styleId": style_id})
        _add(style, W, "name", **{"val": style_id})
        if style_id == "Normal":
            style.set(_attr(W, "default"), "1")
        ppr = _add(style, W, "pPr")
        _add(ppr, W, "spacing", **{"before": before, "after": after, "line": line, "lineRule": "auto"})
        rpr = _add(style, W, "rPr")
        rfonts = _add(rpr, W, "rFonts")
        for name in ("ascii", "hAnsi", "eastAsia", "cs"):
            rfonts.set(_attr(W, name), font)
        _add(rpr, W, "sz", **{"val": size})
        _add(rpr, W, "szCs", **{"val": size})
        _add(rpr, W, "color", **{"val": color})
        if style_id.startswith("Heading"):
            _add(rpr, W, "b")
    return ET.tostring(styles, encoding="utf-8", xml_declaration=True)


def _numbering_xml() -> bytes:
    numbering = ET.Element(_q(W, "numbering"))
    for abstract_id, fmt, marker in ((0, "bullet", "•"), (1, "decimal", "%1.")):
        abstract = _add(numbering, W, "abstractNum", **{"abstractNumId": str(abstract_id)})
        _add(abstract, W, "multiLevelType", **{"val": "singleLevel"})
        level = _add(abstract, W, "lvl", **{"ilvl": "0"})
        _add(level, W, "start", **{"val": "1"})
        _add(level, W, "numFmt", **{"val": fmt})
        _add(level, W, "lvlText", **{"val": marker})
        ppr = _add(level, W, "pPr")
        _add(ppr, W, "ind", **{"left": "720", "hanging": "360"})
    for num_id, abstract_id in ((1, 0), (2, 1)):
        num = _add(numbering, W, "num", **{"numId": str(num_id)})
        _add(num, W, "abstractNumId", **{"val": str(abstract_id)})
    return ET.tostring(numbering, encoding="utf-8", xml_declaration=True)


def _content_types(media_extensions: set[str]) -> bytes:
    root = ET.Element(_q(CT, "Types"))
    defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml"}
    defaults.update({"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp"})
    for extension, content_type in sorted(defaults.items()):
        _add(root, CT, "Default", **{"Extension": extension, "ContentType": content_type})
    overrides = {
        "/word/document.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
        "/word/styles.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml",
        "/word/numbering.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml",
        "/docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
        "/docProps/custom.xml": "application/vnd.openxmlformats-officedocument.custom-properties+xml",
    }
    for part, content_type in overrides.items():
        _add(root, CT, "Override", **{"PartName": part, "ContentType": content_type})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _root_rels() -> bytes:
    root = ET.Element(_q(REL, "Relationships"))
    _add(root, REL, "Relationship", **{"Id": "rId1", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument", "Target": "word/document.xml"})
    _add(root, REL, "Relationship", **{"Id": "rId2", "Type": "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "Target": "docProps/core.xml"})
    _add(root, REL, "Relationship", **{"Id": "rId3", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties", "Target": "docProps/app.xml"})
    _add(root, REL, "Relationship", **{"Id": "rId4", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties", "Target": "docProps/custom.xml"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _core_xml() -> bytes:
    root = ET.Element(_q(CP, "coreProperties"))
    _add(root, DC, "creator").text = "Falconest local PDF rich-text exporter"
    _add(root, DC, "title").text = "PDF rich-text transcription"
    _add(root, DC, "description").text = "Source-fidelity DOCX export; LaTeX and review states are preserved explicitly."
    _add(root, DCTERMS, "created", **{_attr(XSI, "type"): "dcterms:W3CDTF"}).text = "2026-01-01T00:00:00Z"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _app_xml() -> bytes:
    root = ET.Element("{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Properties")
    root.set("xmlns:vt", "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes")
    _add(root, "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties", "Application").text = "Falconest"
    _add(root, "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties", "DocSecurity").text = "0"
    _add(root, "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties", "ScaleCrop").text = "false"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _custom_xml(document: dict[str, Any]) -> bytes:
    props = ET.Element("Properties", {"xmlns": "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties", "xmlns:vt": "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"})
    values = {
        "falconest_output_schema": str(document.get("schema_version") or ""),
        "falconest_source_sha256": str(document.get("source", {}).get("sha256") or ""),
        "falconest_formula_policy": "LaTeX source is preserved as text; native OMML is not claimed",
        "falconest_claim_boundary": "DOCX layout is an editable rich-text projection, not PDF pixel equivalence",
    }
    for index, (name, value) in enumerate(values.items(), 2):
        prop = ET.SubElement(props, "{http://schemas.openxmlformats.org/officeDocument/2006/custom-properties}property", {"name": name, "fmtid": "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}", "pid": str(index)})
        child = ET.SubElement(prop, "{http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes}lpwstr")
        child.text = value
    return ET.tostring(props, encoding="utf-8", xml_declaration=True)


def _document_rels(image_relationships: list[tuple[str, str]]) -> bytes:
    root = ET.Element(_q(REL, "Relationships"))
    _add(root, REL, "Relationship", **{"Id": "rIdStyles", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "Target": "styles.xml"})
    _add(root, REL, "Relationship", **{"Id": "rIdNumbering", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering", "Target": "numbering.xml"})
    for relationship_id, target in image_relationships:
        _add(root, REL, "Relationship", **{"Id": relationship_id, "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "Target": target})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _document_xml(document: dict[str, Any], raw_root: Path) -> tuple[bytes, list[tuple[str, Path]]]:
    root = ET.Element(_q(W, "document"))
    body = _add(root, W, "body")
    image_files: list[tuple[str, Path]] = []
    next_image_id = 1
    next_doc_pr_id = 1

    def image_paragraph(block: dict[str, Any], asset: Path, alt: str) -> ET.Element:
        nonlocal next_image_id, next_doc_pr_id
        paragraph = ET.Element(_q(W, "p"))
        _paragraph_properties(paragraph, style="Normal", review=bool(block.get("requires_review")))
        extension = asset.suffix.lower().lstrip(".") or "png"
        filename = f"image{next_image_id}.{extension}"
        relationship_id = f"rIdImage{next_image_id}"
        next_image_id += 1
        image_files.append((filename, asset))
        _image_drawing(
            paragraph,
            asset,
            relationship_id=relationship_id,
            doc_pr_id=next_doc_pr_id,
            alt=alt,
        )
        next_doc_pr_id += 1
        return paragraph

    for block in document.get("blocks", []):
        if not isinstance(block, dict) or block.get("suppressed"):
            continue
        block_type = str(block.get("type") or "")
        review = bool(block.get("requires_review"))
        block_id = str(block.get("id") or "")
        marker_state = [False]

        def append_block_node(node: ET.Element) -> None:
            if not marker_state[0]:
                _embed_block_id(node, block_id)
                marker_state[0] = True
            body.append(node)

        if block_type == "heading":
            level = max(1, min(int(block.get("level") or 1), 3))
            append_block_node(_paragraph(block.get("text") or "", style=f"Heading{level}", review=review))
        elif block_type in {"paragraph", "quote", "code"}:
            paragraph = _paragraph_with_spans(block) if block_type == "paragraph" else _paragraph(
                block.get("text") or block.get("markdown") or "",
                style="Normal",
                font="Consolas" if block_type == "code" else None,
                review=review,
            )
            append_block_node(paragraph)
        elif block_type == "list":
            items = block.get("items")
            if not isinstance(items, list):
                items = str(block.get("text") or "").splitlines()
            number_id = 2 if str(block.get("ordered") or "").lower() == "true" else 1
            for item in items:
                append_block_node(_paragraph(item, num_id=number_id, review=review))
        elif block_type == "formula":
            latex = str(block.get("latex") or "")
            append_block_node(_paragraph(f"\\[\n{latex}\n\\]", style="Formula", font="Consolas", review=review))
            fallback = block.get("formula_visual_fallback")
            if isinstance(fallback, dict):
                fallback_asset = (raw_root / str(fallback.get("source_asset") or "")).resolve()
                if fallback_asset.is_file() and raw_root.resolve() in fallback_asset.parents:
                    append_block_node(image_paragraph(block, fallback_asset, str(fallback.get("alt") or "源 PDF 公式原貌图")))
        elif block_type == "image":
            asset = _resolve_asset(block, raw_root)
            image = block.get("image") if isinstance(block.get("image"), dict) else {}
            alt = str(image.get("alt") or image.get("caption") or block.get("description") or "PDF image")
            if asset:
                image_node = image_paragraph(block, asset, alt)
                fallback = block.get("image_visual_fallback")
                provenance = block.get("provenance")
                primary_value = (
                    str(provenance.get("source_asset") or "")
                    if isinstance(provenance, dict)
                    else ""
                )
                primary_available = bool(
                    primary_value
                    and (raw_root / primary_value).resolve().is_file()
                    and raw_root.resolve() in (raw_root / primary_value).resolve().parents
                )
                if (
                    isinstance(fallback, dict)
                    and str(fallback.get("source_asset") or "")
                    and not primary_available
                ):
                    _add_run(image_node, "[FALCONEST_IMAGE_VISUAL_FALLBACK]", hidden=True)
                append_block_node(image_node)
            else:
                # Preserve the block boundary even when the source image asset
                # is unavailable; never silently drop a mixed-content block.
                append_block_node(
                    _paragraph(
                        "[FALCONEST_IMAGE_ASSET_UNAVAILABLE]",
                        style="Caption",
                        review=True,
                    )
                )
            caption = str(image.get("caption") or block.get("description") or "").strip()
            if caption:
                append_block_node(_paragraph(caption, style="Caption", italic=True, review=review))
            visible_text = ""
            for candidate in block.get("field_candidates", {}).get("image.visible_text", []) if isinstance(block.get("field_candidates"), dict) else []:
                if isinstance(candidate, dict) and candidate.get("selected") is True:
                    visible_text = str(candidate.get("value") or "").strip()
                    break
            if visible_text:
                append_block_node(_paragraph(f"图片内可见文字：{visible_text}", bold=True, review=True))
            fields = block.get("field_candidates")
            review_candidates: list[str] = []
            if isinstance(fields, dict):
                for field, candidates in fields.items():
                    if not str(field).startswith("image.") or not isinstance(candidates, list):
                        continue
                    for candidate in candidates:
                        if not isinstance(candidate, dict) or candidate.get("selected") is True:
                            continue
                        value = str(candidate.get("value") or "").strip()
                        if value:
                            provider = str(candidate.get("source") or "unknown")
                            role = str(candidate.get("role") or field)
                            review_candidates.append(f"{provider} / {role}: {value}")
            if review_candidates:
                append_block_node(_paragraph("Review-only image candidates (not selected):", style="Caption", review=True))
                for candidate in review_candidates:
                    append_block_node(_paragraph(candidate, style="Normal", review=True))
        elif block_type == "table":
            caption = str(block.get("caption") or "").strip()
            if caption:
                append_block_node(_paragraph(caption, style="Caption", bold=True, review=review))
            append_block_node(_table_element(block))
        else:
            append_block_node(_paragraph("---", review=review))
    sect = _add(body, W, "sectPr")
    _add(sect, W, "pgSz", **{"w": str(PAGE_WIDTH_DXA), "h": str(PAGE_HEIGHT_DXA)})
    _add(sect, W, "pgMar", **{"top": str(MARGIN_DXA), "right": str(MARGIN_DXA), "bottom": str(MARGIN_DXA), "left": str(MARGIN_DXA), "header": "708", "footer": "708", "gutter": "0"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), image_files


def render_document_docx(document: dict[str, Any], output_path: Path, raw_root: Path) -> Path:
    """Write a source-fidelity DOCX projection and return its path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    document_xml, image_files = _document_xml(document, raw_root)
    image_relationships = [
        (f"rIdImage{index}", f"media/{filename}")
        for index, (filename, _asset) in enumerate(image_files, 1)
    ]
    media_extensions = {Path(filename).suffix.lower().lstrip(".") for filename, _ in image_files}
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _content_types(media_extensions))
        archive.writestr("_rels/.rels", _root_rels())
        archive.writestr("docProps/core.xml", _core_xml())
        archive.writestr("docProps/app.xml", _app_xml())
        archive.writestr("docProps/custom.xml", _custom_xml(document))
        archive.writestr("word/document.xml", document_xml)
        archive.writestr("word/styles.xml", _styles_xml())
        archive.writestr("word/numbering.xml", _numbering_xml())
        archive.writestr("word/_rels/document.xml.rels", _document_rels(image_relationships))
        for filename, asset in image_files:
            archive.write(asset, f"word/media/{filename}")
    return output_path
