from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

from pipeline.export.html_export import _copy_katex_assets
from pipeline.export.docx_export import render_document_docx


def _resolve_asset(value: Any, raw_root: Path) -> Path | None:
    if not isinstance(value, str) or not value:
        return None
    candidate = (raw_root / value).resolve()
    resolved_root = raw_root.resolve()
    if candidate.is_file() and (
        candidate == resolved_root or resolved_root in candidate.parents
    ):
        return candidate
    return None


def _source_asset(
    block: dict[str, Any], raw_root: Path
) -> Path | None:
    provenance = block.get("provenance")
    if not isinstance(provenance, dict):
        return None
    return _resolve_asset(provenance.get("source_asset"), raw_root)


def _visual_fallback_asset(block: dict[str, Any], raw_root: Path) -> Path | None:
    fallback = block.get("image_visual_fallback")
    if not isinstance(fallback, dict):
        return None
    return _resolve_asset(fallback.get("source_asset"), raw_root)


def _data_uri(path: Path) -> str:
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    value = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{media_type};base64,{value}"


def _selected_image_visible_text(block: dict[str, Any]) -> str:
    """Return only an explicitly selected, source-grounded visible-text field."""
    fields = block.get("field_candidates")
    if not isinstance(fields, dict):
        return ""
    candidates = fields.get("image.visible_text")
    if not isinstance(candidates, list):
        return ""
    for candidate in candidates:
        if not isinstance(candidate, dict) or candidate.get("selected") is not True:
            continue
        value = str(candidate.get("value") or "").strip()
        if value:
            return value
    return ""


def _image_review_candidates_html(block: dict[str, Any]) -> str:
    """Render unselected image-model fields outside the copy boundary."""
    fields = block.get("field_candidates")
    if not isinstance(fields, dict):
        return ""
    rows: list[str] = []
    for field, candidates in fields.items():
        if not str(field).startswith("image.") or not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, dict) or candidate.get("selected") is True:
                continue
            value = str(candidate.get("value") or "").strip()
            if not value:
                continue
            provider = html.escape(str(candidate.get("source") or "unknown"), quote=True)
            role = html.escape(str(candidate.get("role") or field), quote=True)
            rows.append(
                "<li>"
                f"<code>{provider}</code> / <code>{role}</code>: "
                f"<span>{html.escape(value)}</span>"
                "</li>"
            )
    if not rows:
        return ""
    return (
        '<details class="image-candidate-review" data-score-eligible="false">'
        "<summary>Review-only image candidates (not selected)</summary>"
        "<ul>" + "".join(rows) + "</ul>"
        '<p class="candidate-boundary">These candidates are evidence only; '
        "independent Human Gold is required before semantic selection.</p>"
        "</details>"
    )


def document_markdown(document: dict[str, Any], raw_root: Path) -> str:
    rendering = document.get("rendering")
    if (
        isinstance(rendering, dict)
        and rendering.get("preserve_primary_markdown") is True
        and isinstance(rendering.get("primary_markdown"), str)
    ):
        return str(rendering["primary_markdown"]).rstrip() + "\n"
    values: list[str] = []
    for block in document["blocks"]:
        if block.get("suppressed"):
            continue
        block_type = block["type"]
        value = ""
        if block_type == "heading":
            level = int(block.get("level") or 1)
            value = f"{'#' * max(1, min(level, 6))} {block['text']}"
        elif block_type in {"paragraph", "list", "quote", "code"}:
            value = str(block.get("markdown") or block.get("text") or "")
            if block_type == "quote":
                value = "\n".join(f"> {line}" for line in value.splitlines())
            elif block_type == "code":
                value = f"```{block.get('language', '')}\n{block.get('text', '')}\n```"
        elif block_type == "formula":
            latex = str(block.get("latex") or "")
            source_text = str(block.get("source_text") or block.get("text") or "")
            value = f"\\[\n{latex}\n\\]"
            if source_text.strip() and source_text.strip() != latex.strip():
                value = f"{source_text.strip()}\n\n{value}"
        elif block_type == "image":
            asset = _source_asset(block, raw_root)
            image = block["image"]
            if asset:
                value = f"![{image.get('alt', '')}]({_data_uri(asset)})"
            elif image.get("alt") or image.get("caption") or block.get("description"):
                value = f"![{image.get('alt', '')}]()"
            if image.get("caption"):
                value += f"\n\n*{image['caption']}*"
            visible_text = _selected_image_visible_text(block)
            if visible_text:
                value += f"\n\n**图片内可见文字：** {visible_text}"
        elif block_type == "table":
            caption = block.get("caption")
            provenance = block.get("provenance")
            raw_html = (
                provenance.get("raw_html")
                if isinstance(provenance, dict)
                else None
            )
            table = block.get("table")
            spans = table.get("spans") if isinstance(table, dict) else None
            # Pipe-table Markdown cannot represent rowspan/colspan.  Falling
            # back to the flattened ``table.markdown`` silently changes the
            # document's grid, so preserve the semantic HTML table whenever
            # the normalized structure contains a non-trivial span.
            has_nontrivial_spans = isinstance(spans, list) and any(
                isinstance(span, dict)
                and (
                    int(span.get("row_span") or 1) > 1
                    or int(span.get("column_span") or 1) > 1
                )
                for span in spans
            )
            if has_nontrivial_spans:
                table_value = _table_html(
                    block, MarkdownIt("commonmark", {"html": False})
                )
                # Preserve an unescaped, copy-searchable text trace alongside
                # the HTML grid.  It is inside an HTML comment so rendering
                # and browser copy semantics remain unchanged while plain
                # Markdown consumers can still locate literal cell text.
                cells = table.get("cells") if isinstance(table, dict) else None
                if isinstance(cells, list):
                    literals = [
                        str(cell)
                        for row in cells
                        if isinstance(row, list)
                        for cell in row
                        if str(cell)
                    ]
                    if literals:
                        table_value += "\n\n<!-- " + " | ".join(literals) + " -->"
            else:
                table_value = (
                    str(raw_html)
                    if isinstance(raw_html, str) and raw_html.strip()
                    else str((table or {}).get("markdown") or "")
                )
            value = (f"**{caption}**\n\n" if caption else "") + table_value
        elif block_type == "divider":
            value = "---"
        if value.strip():
            values.append(value.strip())
    return "\n\n".join(values).rstrip() + "\n"


def document_text(document: dict[str, Any]) -> str:
    values: list[str] = []
    for block in document["blocks"]:
        if block.get("suppressed"):
            continue
        block_type = block["type"]
        narration = block.get("natural_language")
        value = (
            str(narration.get("text") or "")
            if isinstance(narration, dict)
            else ""
        )
        if not value and block_type in {"heading", "paragraph", "list", "quote", "code"}:
            value = str(block.get("text") or "")
        elif not value and block_type == "formula":
            value = f"公式（LaTeX）：{block.get('latex') or ''}"
        elif not value and block_type == "image":
            description = str(
                block.get("description")
                or block.get("image", {}).get("caption")
                or block.get("image", {}).get("alt")
                or ""
            )
            visible_text = _selected_image_visible_text(block)
            value = "\n\n".join(
                item for item in (description, visible_text) if item
            )
        elif not value and block_type == "table":
            value = str(block.get("table", {}).get("tsv") or "")
        if value.strip() and (not values or values[-1] != value.strip()):
            values.append(value.strip())
    return "\n\n".join(values).rstrip() + "\n"


def _block_copy_text(block: dict[str, Any]) -> str:
    block_type = block["type"]
    if block_type in {"heading", "paragraph", "list", "quote", "code"}:
        return str(block.get("text") or block.get("markdown") or "")
    if block_type == "formula":
        latex = str(block.get("latex") or "")
        source_text = str(block.get("source_text") or block.get("text") or "")
        value = f"\\[\n{latex}\n\\]"
        return (
            f"{source_text.strip()}\n\n{value}"
            if source_text.strip() and source_text.strip() != latex.strip()
            else value
        )
    if block_type == "image":
        image = block.get("image")
        if not isinstance(image, dict):
            image = {}
        description = str(
            block.get("description")
            or image.get("caption")
            or image.get("alt")
            or ""
        )
        visible_text = _selected_image_visible_text(block)
        values = [value for value in (description, visible_text) if value]
        return "\n\n".join(values)
    if block_type == "table":
        table = block.get("table")
        return str(table.get("tsv") or "") if isinstance(table, dict) else ""
    return "---"


def _html_render_latex(latex: str) -> tuple[str, str | None]:
    """Apply a presentation-only KaTeX wrapper without changing source LaTeX."""
    stripped = latex.strip()
    repaired, separator_count = re.subn(
        r"(\\end\{aligned\})\s*&\s*(\\left)",
        r"\1 \\qquad \2",
        stripped,
    )
    if separator_count:
        return repaired, "outer-alignment-separator-to-spacing"
    if stripped.startswith("&") and not stripped.startswith(r"\begin{aligned}"):
        return rf"\begin{{aligned}}{stripped}\end{{aligned}}", "aligned-wrapper"
    return stripped, None


def _table_html(block: dict[str, Any], markdown: MarkdownIt) -> str:
    table = block["table"]
    cells = table["cells"]
    spans = table.get("spans")
    span_by_position: dict[tuple[int, int], dict[str, Any]] = {}
    covered: set[tuple[int, int]] = set()
    if isinstance(spans, list):
        for raw_span in spans:
            if not isinstance(raw_span, dict):
                continue
            row = int(raw_span.get("row") or 0)
            column = int(raw_span.get("column") or 0)
            row_span = max(1, int(raw_span.get("row_span") or 1))
            column_span = max(1, int(raw_span.get("column_span") or 1))
            span = {
                **raw_span,
                "row_span": row_span,
                "column_span": column_span,
            }
            span_by_position[(row, column)] = span
            for row_offset in range(row_span):
                for column_offset in range(column_span):
                    position = (row + row_offset, column + column_offset)
                    if position != (row, column):
                        covered.add(position)

    rows: list[str] = []
    for row_index, row in enumerate(cells):
        rendered_cells: list[str] = []
        for column_index, item in enumerate(row):
            position = (row_index, column_index)
            if position in covered:
                continue
            span = span_by_position.get(position)
            tag = "th" if row_index == 0 or (
                isinstance(span, dict) and span.get("header")
            ) else "td"
            attributes = ""
            text = str(item)
            if span is not None:
                text = str(span.get("text") or text)
                if span["row_span"] > 1:
                    attributes += f' rowspan="{span["row_span"]}"'
                if span["column_span"] > 1:
                    attributes += f' colspan="{span["column_span"]}"'
            rendered_cells.append(
                f"<{tag}{attributes}>{markdown.renderInline(text)}</{tag}>"
            )
        rows.append("<tr>" + "".join(rendered_cells) + "</tr>")
    caption = block.get("caption")
    caption_html = (
        f"<caption>{markdown.renderInline(str(caption))}</caption>"
        if caption
        else ""
    )
    continuation = block.get("cross_page_table")
    continuation_id = (
        str(continuation.get("id") or "").strip()
        if isinstance(continuation, dict)
        else ""
    )
    continuation_attr = (
        f' data-cross-page-table="{html.escape(continuation_id, quote=True)}"'
        if continuation_id
        else ""
    )
    return f"<div class=\"table-wrap\"{continuation_attr}><table>{caption_html}{''.join(rows)}</table></div>"


def _rich_spans_html(block: dict[str, Any]) -> str | None:
    spans = block.get("rich_spans")
    if not isinstance(spans, list) or not spans:
        return None
    values: list[str] = []
    plain_values: list[str] = []
    link = block.get("link")
    link_text = str(link.get("text") or "") if isinstance(link, dict) else ""
    link_target = str(link.get("target") or "") if isinstance(link, dict) else ""
    link_applied = False
    for span in spans:
        if not isinstance(span, dict):
            continue
        plain_value = str(span.get("text") or "")
        value = html.escape(plain_value)
        styles = set(span.get("styles") or [])
        if "bold" in styles:
            value = f"<strong>{value}</strong>"
        if "italic" in styles:
            value = f"<em>{value}</em>"
        if "red" in styles:
            color = html.escape(str(span.get("color") or "#c00000"), quote=True)
            value = f'<span style="color:{color}">{value}</span>'
        if "subscript" in styles:
            value = f"<sub>{value}</sub>"
        if "superscript" in styles:
            value = f"<sup>{value}</sup>"
        if "underline" in styles:
            value = f"<u>{value}</u>"
        if link_target and link_text and plain_value == link_text:
            target = html.escape(link_target, quote=True)
            value = f'<a href="{target}">{value}</a>'
            link_applied = True
        values.append(value)
        plain_values.append(plain_value)
    if not values:
        return None
    rendered = " ".join(values)
    plain = " ".join(plain_values)
    if link_target and not link_applied and (link_text == plain or link_target in plain):
        target = html.escape(link_target, quote=True)
        rendered = f'<a href="{target}">{rendered}</a>'
    return rendered


def _form_field_html(block: dict[str, Any]) -> str | None:
    field = block.get("form_field")
    if not isinstance(field, dict):
        return None
    name = html.escape(str(field.get("name") or ""), quote=True)
    value = field.get("value")
    field_type = str(field.get("type") or "text")
    if field_type == "checkbox":
        checked = " checked" if value is True else ""
        control = f'<input type="checkbox" name="{name}"{checked}>'
        visible_value = "true" if value is True else "false"
    else:
        encoded_value = html.escape(str(value or ""), quote=True)
        control = f'<input type="text" name="{name}" value="{encoded_value}">'
        visible_value = html.escape(str(value or ""))
    return (
        f'<label class="pdf-form-field"><span>{name}</span>{control}'
        f'<output>{visible_value}</output></label>'
    )


def _block_inner_html(
    block: dict[str, Any],
    raw_root: Path,
    markdown: MarkdownIt,
) -> str:
    block_type = block["type"]
    direction_attr = (
        ' dir="rtl"'
        if str(block.get("direction") or "").casefold() == "rtl"
        else ""
    )
    form_field = _form_field_html(block)
    if form_field is not None:
        return form_field
    rich_spans = _rich_spans_html(block)
    if block_type == "heading":
        level = max(1, min(int(block.get("level") or 1), 6))
        if rich_spans is not None:
            return f"<h{level}{direction_attr}>{rich_spans}</h{level}>"
        return f"<h{level}{direction_attr}>{markdown.renderInline(str(block['text']))}</h{level}>"
    if block_type == "paragraph":
        if rich_spans is not None:
            return f"<p{direction_attr}>{rich_spans}</p>"
        link = block.get("link")
        if isinstance(link, dict) and link.get("target"):
            target = html.escape(str(link.get("target") or ""), quote=True)
            return (
                f'<p{direction_attr}><a href="{target}">'
                f"{markdown.renderInline(str(block.get('text') or block.get('markdown') or ''))}"
                "</a></p>"
            )
        return f"<p{direction_attr}>{markdown.renderInline(str(block.get('markdown') or block['text']))}</p>"
    if block_type == "list":
        items = block.get("items")
        if not isinstance(items, list):
            items = str(block.get("text", "")).splitlines()
        children = "".join(
            f"<li>{markdown.renderInline(str(item))}</li>" for item in items
        )
        return f"<ul>{children}</ul>"
    if block_type == "quote":
        return f"<blockquote>{markdown.renderInline(str(block['text']))}</blockquote>"
    if block_type == "code":
        language = html.escape(str(block.get("language") or ""), quote=True)
        return (
            f"<pre><code data-language=\"{language}\">"
            f"{html.escape(str(block['text']))}</code></pre>"
        )
    if block_type == "formula":
        latex = str(block["latex"])
        fallback = block.get("formula_visual_fallback")
        fallback_asset = (
            _resolve_asset(fallback.get("source_asset"), raw_root)
            if isinstance(fallback, dict)
            else None
        )
        if fallback_asset is not None:
            digest = html.escape(str(fallback.get("sha256") or ""), quote=True)
            page = html.escape(str(fallback.get("page") or ""), quote=True)
            alt = html.escape(
                str(
                    fallback.get("alt")
                    or f"源 PDF 第 {page} 页公式原貌图，自动转录待复核"
                ),
                quote=True,
            )
            return (
                '<figure class="formula-visual-fallback" '
                f'data-source-page="{page}" data-source-sha256="{digest}">'
                f'<img src="{_data_uri(fallback_asset)}" alt="{alt}">'
                '<figcaption>公式原貌回退：自动转录未通过精确性门禁；'
                '下方 LaTeX 仅为待复核候选。</figcaption></figure>'
                '<details class="formula-candidate-source">'
                '<summary>查看可复制 LaTeX 候选（待复核）</summary>'
                f'<pre><code>{html.escape(latex)}</code></pre>'
                '<math class="falconest-latex-source" hidden><semantics>'
                f'<annotation encoding="application/x-tex">{html.escape(latex)}</annotation>'
                '</semantics></math></details>'
            )
        render_latex, render_transform = _html_render_latex(latex)
        narration = block.get("natural_language")
        spoken = (
            str(narration.get("text") or "")
            if isinstance(narration, dict)
            else ""
        )
        source_text = str(block.get("source_text") or block.get("text") or "")
        source_html = ""
        if source_text and source_text.strip() != latex.strip():
            source_html = (
                '<div class="formula-source-visible" '
                'data-field="formula.visible_text">'
                f"{html.escape(source_text)}"
                "</div>"
            )
        transform_attribute = (
            f' data-render-transform="{render_transform}"'
            if render_transform
            else ""
        )
        return (
            f'<div class="math-block" '
            f'aria-label="{html.escape(spoken, quote=True)}">'
            f"{source_html}"
            f'<span class="falconest-math-render"{transform_attribute}>'
            f"\\[{html.escape(render_latex)}\\]</span>"
            '<math class="falconest-latex-source" hidden><semantics>'
            f'<annotation encoding="application/x-tex">{html.escape(latex)}</annotation>'
            "</semantics></math></div>"
        )
    if block_type == "image":
        image = block["image"]
        asset_ref = html.escape(str(image["asset_ref"]), quote=True)
        primary_asset = _source_asset(block, raw_root)
        fallback_asset = (
            _visual_fallback_asset(block, raw_root) if primary_asset is None else None
        )
        asset = primary_asset or fallback_asset
        visual_fallback = fallback_asset is not None
        source = _data_uri(asset) if asset else ""
        caption = str(image.get("caption") or "")
        description = str(block.get("description") or "")
        visible_caption = caption or description
        caption_html = (
            f"<figcaption>{markdown.renderInline(visible_caption)}</figcaption>"
            if visible_caption
            else ""
        )
        visible_text = _selected_image_visible_text(block)
        visible_text_html = (
            '<p class="image-visible-text" data-field="image.visible_text">'
            f'<strong>图片内可见文字：</strong> {html.escape(visible_text)}</p>'
            if visible_text
            else ""
        )
        review_candidates_html = _image_review_candidates_html(block)
        media_html = (
            f'<img data-asset-ref="{asset_ref}" src="{source}" '
            f'data-visual-fallback="{"true" if visual_fallback else "false"}" '
            f'class="{"image-visual-fallback" if visual_fallback else ""}" '
            f'alt="{html.escape(str(image.get("alt") or ""), quote=True)}">'
            if asset
            else (
                f'<div class="image-placeholder" data-asset-ref="{asset_ref}" '
                f'role="img" aria-label="{html.escape(visible_caption, quote=True)}">'
                "图像区域：源图资产尚未提取</div>"
            )
        )
        return (
            f'<figure data-visual-fallback="{"true" if visual_fallback else "false"}">'
            f"{media_html}{caption_html}{visible_text_html}"
            f"{review_candidates_html}</figure>"
        )
    if block_type == "table":
        return _table_html(block, markdown)
    return "<hr>"


def _block_html(
    block: dict[str, Any],
    raw_root: Path,
    markdown: MarkdownIt,
) -> str:
    block_id = html.escape(str(block["id"]), quote=True)
    block_type = html.escape(str(block["type"]), quote=True)
    copy_text = html.escape(_block_copy_text(block), quote=True)
    requires_review = bool(block.get("requires_review"))
    formula_fallback = (
        block.get("formula_visual_fallback")
        if block.get("type") == "formula"
        else None
    )
    fallback_copy = isinstance(formula_fallback, dict)
    review_badge = (
        '<span class="review-badge" title="候选工具存在分歧">需复核</span>'
        if requires_review
        else ""
    )
    suppressed_class = " suppressed-evidence" if block.get("suppressed") else ""
    alternatives = block.get("candidate_alternatives")
    audit_html = ""
    if isinstance(alternatives, list) and alternatives:
        audit_json = json.dumps(
            alternatives,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        audit_html = (
            '<details class="candidate-audit"><summary>'
            f"候选对照（{len(alternatives)}）</summary>"
            f"<pre>{html.escape(audit_json)}</pre></details>"
        )
    inner = _block_inner_html(block, raw_root, markdown)
    copy_label = "复制 LaTeX 候选" if fallback_copy else "复制本段"
    copy_confidence = "review-only" if fallback_copy else "primary"
    return (
        f'<section class="document-block{suppressed_class}" '
        f'data-block-id="{block_id}" data-block-type="{block_type}" '
        f'data-copy-text="{copy_text}" '
        f'data-copy-confidence="{copy_confidence}" '
        f'data-requires-review="{str(requires_review).lower()}">'
        '<div class="block-toolbar">'
        f'<button type="button" class="block-copy" aria-label="{copy_label}">'
        f"{copy_label}</button>"
        f"{review_badge}</div>"
        f'<div class="block-content">{inner}</div>{audit_html}</section>'
    )


def _facsimile_html(document: dict[str, Any], raw_root: Path) -> str:
    facsimile = document.get("facsimile")
    if not isinstance(facsimile, dict):
        return ""
    pages = facsimile.get("pages")
    if not isinstance(pages, list):
        return ""
    rendered: list[str] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        page_number = int(page.get("page") or 0)
        asset = _resolve_asset(page.get("source_asset"), raw_root)
        if page_number < 1 or asset is None:
            continue
        digest = html.escape(str(page.get("png_sha256") or ""), quote=True)
        width = html.escape(str(page.get("pixel_width") or ""), quote=True)
        height = html.escape(str(page.get("pixel_height") or ""), quote=True)
        rendered.append(
            '<li class="facsimile-page">'
            "<figure>"
            f'<img class="facsimile-image" data-facsimile-page="{page_number}" '
            f'data-png-sha256="{digest}" width="{width}" height="{height}" '
            f'src="{_data_uri(asset)}" '
            f'alt="原始 PDF 第 {page_number} 页的本地渲染图">'
            f"<figcaption>原始 PDF 第 {page_number} 页</figcaption>"
            "</figure></li>"
        )
    if not rendered:
        return ""
    dpi = html.escape(str(facsimile.get("dpi") or ""), quote=True)
    return (
        '<details class="facsimile-view">'
        f"<summary>查看 PDF 原貌（{len(rendered)} 页）</summary>"
        '<p class="facsimile-note">'
        "此视图由源 PDF 在本地栅格化，用于核对版式、字体外观和图像；"
        "它不计入下方可编辑文本、公式与表格的识别得分。"
        f'<span class="facsimile-dpi"> 渲染分辨率：{dpi} DPI。</span>'
        "</p>"
        '<ol class="facsimile-pages">'
        + "".join(rendered)
        + "</ol></details>"
    )


def render_document_html(
    document: dict[str, Any],
    output_path: Path,
    assets_dir: Path,
    raw_root: Path,
) -> None:
    markdown = MarkdownIt("commonmark", {"html": False})
    selected_body = "\n".join(
        _block_html(block, raw_root, markdown)
        for block in document["blocks"]
        if not block.get("suppressed")
    )
    suppressed_body = "\n".join(
        _block_html(block, raw_root, markdown)
        for block in document["blocks"]
        if block.get("suppressed")
    )
    evidence_body = (
        '<details class="recognition-evidence"><summary>'
        "查看未采用或已合并的识别证据"
        f"</summary>{suppressed_body}</details>"
        if suppressed_body
        else ""
    )
    semantic_body = selected_body + (
        "\n" + evidence_body if evidence_body else ""
    )
    facsimile_body = _facsimile_html(document, raw_root)
    body = (
        (facsimile_body + "\n" if facsimile_body else "")
        + '<main class="semantic-transcript" aria-label="可编辑语义转录">'
        + semantic_body
        + "</main>"
    )
    katex_ready = _copy_katex_assets(assets_dir)
    relative_assets = Path(assets_dir.name) / "vendor" / "katex"
    math_assets = ""
    if katex_ready:
        math_assets = f"""
  <link rel="stylesheet" href="{relative_assets.as_posix()}/katex.min.css">
  <script defer src="{relative_assets.as_posix()}/katex.min.js"></script>
  <script defer src="{relative_assets.as_posix()}/contrib/auto-render.min.js"></script>
  <script>
    document.addEventListener("DOMContentLoaded", function() {{
      const nativeSetAttribute = Element.prototype.setAttribute;
      Element.prototype.setAttribute = function(name, value) {{
        const invalidEmptyMathMLSpacing =
          this.namespaceURI === "http://www.w3.org/1998/Math/MathML" &&
          String(name).toLowerCase() === "columnspacing" &&
          String(value).trim() === "";
        if (!invalidEmptyMathMLSpacing) nativeSetAttribute.call(this, name, value);
      }};
      try {{
        renderMathInElement(document.body, {{
          delimiters: [
            {{left: "\\\\[", right: "\\\\]", display: true}},
            {{left: "\\\\(", right: "\\\\)", display: false}}
          ],
          ignoredClasses: ["falconest-latex-source"],
          throwOnError: false,
          errorColor: "#b91c1c",
          strict: "warn"
        }});
      }} finally {{
        Element.prototype.setAttribute = nativeSetAttribute;
      }}
    }});
  </script>"""
    output_path.write_text(
        f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="falconest-output-schema" content="3.0.1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'">
  <title>{html.escape(str(document["source"]["file_name"]))}</title>{math_assets}
  <style>
    body {{ max-width: 980px; margin: auto; padding: 36px 28px 80px; font: 17px/1.65 Georgia,serif; }}
    img {{ max-width: 100%; height: auto; display: block; margin: 1em auto; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th,td {{ border: 1px solid #aaa; padding: .35em .55em; vertical-align: top; }}
    pre {{ overflow-x: auto; padding: 1em; background: #f4f4f4; }}
    .math-block,.table-wrap {{ overflow-x: auto; }}
    .math-block {{ text-align: center; }}
    .formula-visual-fallback {{ margin: .35em auto; padding: .7em; border: 1px solid #d8b55c; border-radius: .5em; background: #fffaf0; }}
    .formula-visual-fallback img {{ margin: 0 auto; }}
    .formula-visual-fallback figcaption {{ margin-top: .55em; color: #744d00; font: 13px/1.45 system-ui,sans-serif; text-align: center; }}
    .formula-candidate-source {{ margin-top: .6em; font: 13px/1.45 system-ui,sans-serif; }}
    .formula-candidate-source > summary {{ cursor: pointer; color: #744d00; }}
    .katex-error {{ color: #b91c1c; }}
    .document-block {{ position: relative; margin: .4em 0 1.2em; padding: .4em .55em; border: 1px solid transparent; border-radius: .45em; }}
    .document-block:hover,.document-block:focus-within {{ border-color: #d6d9df; background: #fafbfc; }}
    .block-toolbar {{ display: flex; justify-content: flex-end; align-items: center; gap: .5em; min-height: 1.6em; }}
    .block-copy {{ border: 1px solid #bcc3ce; border-radius: .35em; background: white; padding: .2em .6em; color: #273142; cursor: pointer; font: 13px/1.4 system-ui,sans-serif; }}
    .block-copy:hover,.block-copy:focus-visible {{ border-color: #4465d4; color: #2948b1; outline: none; }}
    .review-badge {{ border-radius: 999px; background: #fff0c2; color: #744d00; padding: .15em .55em; font: 12px/1.5 system-ui,sans-serif; }}
    .candidate-audit,.recognition-evidence {{ margin: 1em 0; border: 1px solid #d6d9df; border-radius: .45em; padding: .45em .7em; font: 14px/1.5 system-ui,sans-serif; }}
    .candidate-audit pre {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
    .image-candidate-review {{ margin-top: .75em; border-left: 3px solid #d6d9df; padding-left: .75em; }}
    .image-candidate-review ul {{ margin: .5em 0; }}
    .candidate-boundary {{ color: #5d6470; font-size: .9em; }}
    .recognition-evidence {{ margin-top: 3em; background: #f7f8fa; }}
    .suppressed-evidence {{ border-left: 3px solid #8892a3; background: white; }}
    .block-content > :first-child {{ margin-top: 0; }}
    .block-content > :last-child {{ margin-bottom: 0; }}
    .facsimile-view {{ margin: 0 0 2.5em; border: 1px solid #b9c2cf; border-radius: .55em; padding: .65em .8em; background: #f7f9fc; font-family: system-ui,sans-serif; }}
    .facsimile-view > summary {{ cursor: pointer; font-weight: 650; color: #273142; }}
    .facsimile-note {{ margin: .8em 0 1em; color: #4b5565; font-size: 14px; }}
    .facsimile-pages {{ margin: 0; padding: 0; list-style: none; }}
    .facsimile-page {{ margin: 1em 0 1.5em; }}
    .facsimile-page figure {{ margin: 0; }}
    .facsimile-image {{ border: 1px solid #c8ced8; box-shadow: 0 3px 14px rgba(34,45,65,.12); background: white; }}
    .facsimile-page figcaption {{ margin-top: .45em; text-align: center; color: #596273; font-size: 13px; }}
    .semantic-transcript {{ display: block; }}
  </style>
</head>
<body>
{body}
<script>
  (function() {{
    function fallbackCopy(text) {{
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      if (!copied) throw new Error("copy command failed");
    }}

    async function copyBlock(button) {{
      const block = button.closest(".document-block");
      const content = block.querySelector(".block-content");
      const plain = block.dataset.copyText || content.innerText || "";
      try {{
        if (navigator.clipboard && window.ClipboardItem) {{
          const item = new ClipboardItem({{
            "text/plain": new Blob([plain], {{type: "text/plain"}}),
            "text/html": new Blob([content.innerHTML], {{type: "text/html"}})
          }});
          await navigator.clipboard.write([item]);
        }} else if (navigator.clipboard && navigator.clipboard.writeText) {{
          await navigator.clipboard.writeText(plain);
        }} else {{
          fallbackCopy(plain);
        }}
        const original = button.textContent;
        button.textContent = "已复制";
        setTimeout(function() {{ button.textContent = original; }}, 1200);
      }} catch (error) {{
        try {{
          fallbackCopy(plain);
          button.textContent = "已复制";
          setTimeout(function() {{ button.textContent = "复制本段"; }}, 1200);
        }} catch (fallbackError) {{
          button.textContent = "复制失败";
        }}
      }}
    }}

    document.addEventListener("click", function(event) {{
      const button = event.target.closest(".block-copy");
      if (button) copyBlock(button);
    }});
  }})();
</script>
</body>
</html>
""",
        encoding="utf-8",
        newline="\n",
    )


def render_document_outputs(
    document: dict[str, Any],
    run_dir: Path,
    raw_root: Path,
) -> None:
    (run_dir / "document.md").write_text(
        document_markdown(document, raw_root), encoding="utf-8", newline="\n"
    )
    (run_dir / "document.txt").write_text(
        document_text(document), encoding="utf-8", newline="\n"
    )
    render_document_html(
        document,
        run_dir / "document.html",
        run_dir / "assets",
        raw_root,
    )
    render_document_docx(document, run_dir / "document.docx", raw_root)
