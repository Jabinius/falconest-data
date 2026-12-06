from __future__ import annotations

import html
import json
import re
import hashlib
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Iterator

from pipeline.protocol import OUTPUT_PROTOCOL_VERSION
from pipeline.normalize.pdf_object_layer import (
    apply_pdf_object_layer,
    extract_pdf_object_layer,
)
from pipeline.normalize.native_text_coverage import (
    apply_native_text_coverage_supplements,
    sanitize_block_replacement_characters,
)
from pipeline.normalize.formula_syntax import (
    formula_renderability_risks,
    formula_structure_errors,
    repair_formula_syntax,
)
from pipeline.util import read_json, sha256_file, utc_now


HTML_TAG = re.compile(r"<[^>]+>")
MATH_WRAPPER = re.compile(
    r"^\s*(?:\$\$|\\\[)\s*(.*?)\s*(?:\$\$|\\\])\s*$", re.S
)
INLINE_MATH = re.compile(r"(?<!\\)\$(?!\$)(.+?)(?<!\\)\$|\\\((.*?)\\\)", re.S)
SKIPPED_MINERU_TYPES = {"header", "footer", "page_header", "page_footer", "page_number"}
INLINE_FORMULA_TYPES = {"equation_inline", "inline_equation", "formula_inline"}
IMAGE_ALT_TARGET_LENGTH = 1000
IMAGE_CAPTION_PROTOCOL_LIMIT = 8000
SUBSCRIPT_DIGITS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
LATEX_WORDS = {
    r"\times": " 乘 ",
    r"\cdot": " 乘 ",
    r"\div": " 除以 ",
    r"\pm": " 加或减 ",
    r"\mp": " 减或加 ",
    r"\leq": " 小于等于 ",
    r"\le": " 小于等于 ",
    r"\geq": " 大于等于 ",
    r"\ge": " 大于等于 ",
    r"\neq": " 不等于 ",
    r"\approx": " 约等于 ",
    r"\infty": " 无穷大 ",
    r"\theta": " theta ",
    r"\phi": " phi ",
    r"\rho": " rho ",
    r"\lambda": " lambda ",
    r"\alpha": " alpha ",
    r"\beta": " beta ",
    r"\gamma": " gamma ",
    r"\delta": " delta ",
    r"\pi": " pi ",
    r"\sum": " 求和 ",
    r"\int": " 积分 ",
}


def _page_count(source: Path) -> int:
    if source.suffix.lower() != ".pdf":
        return 1
    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(str(source))
        count = max(1, len(document))
        document.close()
        return count
    except Exception:
        return 1


def _plain_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(
        r"[ \t]+",
        " ",
        html.unescape(HTML_TAG.sub(" ", value)),
    ).strip()


def _protocol_bounded_text(value: str, limit: int) -> tuple[str, bool]:
    """Bound a presentation field without discarding its authoritative source."""
    if len(value) <= limit:
        return value, False
    marker = "…"
    return value[: limit - len(marker)].rstrip() + marker, True


def _attach_mineru_image_metadata(
    block: dict[str, Any],
    *,
    page: int,
    caption: str,
    description: str,
    prefer_description_for_alt: bool,
) -> None:
    """Keep provider image content lossless while bounding protocol UI fields.

    MinerU may place a complete OCR/analysis stream in an image description.
    That stream is evidence, not a suitable accessibility label.  The protocol
    caps ``image.alt`` and ``image.caption``; overflow therefore stays in
    explicit block-level fields (allowed by the protocol) and is audited rather
    than causing the complete document to fail validation.
    """
    full_caption = caption.strip()
    full_description = description.strip()
    if (
        prefer_description_for_alt
        and full_description
        and len(full_description) <= IMAGE_ALT_TARGET_LENGTH
    ):
        alt_source_name = "description"
        alt_source = full_description
    elif full_caption:
        alt_source_name = "caption"
        alt_source = full_caption
    elif prefer_description_for_alt and full_description:
        alt_source_name = "description"
        alt_source = full_description
    else:
        alt_source_name = "fallback"
        alt_source = f"Image on page {page}"

    alt, alt_truncated = _protocol_bounded_text(
        alt_source, IMAGE_ALT_TARGET_LENGTH
    )
    bounded_caption, caption_truncated = _protocol_bounded_text(
        full_caption, IMAGE_CAPTION_PROTOCOL_LIMIT
    )
    block["image"] = {
        "asset_ref": f"asset-{block['id']}",
        "alt": alt,
        "caption": bounded_caption,
    }
    if full_description:
        block["description"] = full_description
    if alt_truncated or caption_truncated:
        block["requires_review"] = True
        if full_description:
            block["provider_image_content"] = full_description
        if caption_truncated:
            block["image_caption_full"] = full_caption
        block["provenance"]["image_text_protocol_guard"] = {
            "policy": "bounded-presentation-fields-lossless-block-overflow-v1",
            "alt_source": alt_source_name,
            "alt_source_length": len(alt_source),
            "alt_source_sha256": hashlib.sha256(
                alt_source.encode("utf-8")
            ).hexdigest(),
            "alt_truncated": alt_truncated,
            "caption_source_length": len(full_caption),
            "caption_source_sha256": hashlib.sha256(
                full_caption.encode("utf-8")
            ).hexdigest(),
            "caption_truncated": caption_truncated,
            "full_content_fields": [
                field
                for field, present in (
                    ("provider_image_content", bool(full_description)),
                    ("image_caption_full", caption_truncated),
                )
                if present
            ],
            "gold_used": False,
        }


def _latex(value: object) -> str:
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    for left, right in (
        ("$$", "$$"),
        (r"\[", r"\]"),
        (r"\(", r"\)"),
        ("$", "$"),
    ):
        if (
            stripped.startswith(left)
            and stripped.endswith(right)
            and len(stripped) >= len(left) + len(right)
        ):
            return stripped[len(left) : len(stripped) - len(right)].strip()
    return stripped


def _rich_spans(value: object) -> tuple[str, str]:
    """Return lossless-ish plain and Markdown views for rich MinerU spans."""
    spans = value if isinstance(value, list) else []
    plain_parts: list[str] = []
    markdown_parts: list[str] = []
    for span in spans:
        if isinstance(span, str):
            plain_parts.append(span)
            markdown_parts.append(span)
            continue
        if not isinstance(span, dict):
            continue
        children = span.get("children")
        if isinstance(children, list):
            plain, markdown = _rich_spans(children)
        else:
            content = span.get("content")
            plain = content if isinstance(content, str) else ""
            markdown = plain
        span_type = str(span.get("type") or "text").lower()
        if span_type in INLINE_FORMULA_TYPES and plain.strip():
            latex = _latex(plain)
            plain = latex
            markdown = f"${latex}$"
        elif span_type == "hyperlink" and plain.strip():
            url = span.get("url")
            if isinstance(url, str) and url:
                markdown = f"[{plain}]({url})"
        plain_parts.append(plain)
        markdown_parts.append(markdown)
    return (
        re.sub(r"[ \t]+", " ", "".join(plain_parts)).strip(),
        re.sub(r"[ \t]+", " ", "".join(markdown_parts)).strip(),
    )


def _formula_natural_language(latex: str) -> tuple[str, bool]:
    """Conservatively verbalize common LaTeX and expose unsupported formulas."""
    source = _latex(latex)
    if not source:
        return "空公式。", False
    if re.search(r"\\begin\s*\{(?:matrix|[bBpvV]?matrix|array|cases|aligned)\}", source):
        return f"公式（LaTeX）：{source}", False
    value = source
    for _ in range(8):
        previous = value
        value = re.sub(
            r"\\frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}",
            lambda match: f"（{match.group(1)}）除以（{match.group(2)}）",
            value,
        )
        value = re.sub(
            r"\\sqrt\s*\{([^{}]+)\}",
            lambda match: f"（{match.group(1)}）的平方根",
            value,
        )
        value = re.sub(
            r"\\(?:mathrm|mathbf|mathsf|textbf|textit|operatorname\*?|pmb|boldsymbol|textstyle|displaystyle|scriptstyle)\s*\{([^{}]*)\}",
            lambda match: match.group(1),
            value,
        )
        if value == previous:
            break
    value = re.sub(
        r"\^\s*\{([^{}]+)\}",
        lambda match: f" 的 {match.group(1).strip()} 次方 ",
        value,
    )
    value = re.sub(
        r"\^\s*([A-Za-z0-9+-]+)",
        lambda match: f" 的 {match.group(1).strip()} 次方 ",
        value,
    )
    value = re.sub(
        r"_\s*\{([^{}]+)\}",
        lambda match: f" 下标 {match.group(1).strip()} ",
        value,
    )
    value = re.sub(
        r"_\s*([A-Za-z0-9+-]+)",
        lambda match: f" 下标 {match.group(1).strip()} ",
        value,
    )
    for command, spoken in LATEX_WORDS.items():
        value = value.replace(command, spoken)
    value = value.replace("=", " 等于 ").replace("+", " 加 ").replace("-", " 减 ")
    value = value.replace(r"\,", " ").replace(r"\quad", " ").replace(r"\;", " ")
    value = re.sub(r"[{}]", " ", value)
    unsupported = bool(re.search(r"\\[A-Za-z]+", value))
    value = re.sub(r"\s+", " ", value).strip()
    if not value or unsupported:
        return f"公式（LaTeX）：{source}", False
    return f"公式：{value}", True


def _naturalize_inline_math(value: str) -> tuple[str, bool]:
    complete = True

    def replace(match: re.Match[str]) -> str:
        nonlocal complete
        spoken, supported = _formula_natural_language(match.group(1) or match.group(2) or "")
        complete = complete and supported
        return spoken.removeprefix("公式：")

    return INLINE_MATH.sub(replace, value), complete


def _inline_formulas(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    formulas: list[str] = []
    for match in INLINE_MATH.finditer(value):
        latex = _latex(match.group(1) or match.group(2) or "")
        if latex:
            formulas.append(latex)
    return formulas


def _unicode_math_exponent(value: str) -> str | None:
    normalized = value.replace("−", "-")
    match = re.fullmatch(r"(-?)([A-Za-z])([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", normalized)
    if not match:
        return None
    return f"{match.group(1)}{match.group(2)}^{match.group(3).translate(SUPERSCRIPT_DIGITS)}"


def _unicode_molecule(value: str) -> str | None:
    match = re.fullmatch(r"(?:[A-Z][a-z]?[₀₁₂₃₄₅₆₇₈₉]*)+", value)
    if not match:
        return None
    converted = re.sub(
        r"([₀₁₂₃₄₅₆₇₈₉]+)",
        lambda item: "_" + item.group(1).translate(SUBSCRIPT_DIGITS),
        value,
    )
    return rf"\mathrm{{{converted}}}"


def _unicode_chemical_equation(value: str) -> str | None:
    tokens = re.split(r"\s*(\+|→)\s*", value.strip())
    if not tokens or len(tokens) % 2 == 0:
        return None
    rendered: list[str] = []
    for index, token in enumerate(tokens):
        if index % 2:
            rendered.append("+" if token == "+" else r"\to")
            continue
        match = re.fullmatch(r"(\d*)([A-Za-z₀₁₂₃₄₅₆₇₈₉]+)", token)
        if not match:
            return None
        molecule = _unicode_molecule(match.group(2))
        if molecule is None:
            return None
        rendered.append(match.group(1) + molecule)
    return "".join(rendered)


def _unicode_formula_semantics(value: str) -> str | None:
    parts = [part.strip() for part in value.split(";")]
    if len(parts) < 2:
        return None
    integral = re.fullmatch(
        r"(?:F\d+:\s*)?∫([₀₁₂₃₄₅₆₇₈₉]+)\^([^ ]+)\s+"
        r"e\^\(([^)]+)\)\s+dx\s*=\s*√([^/\s]+)/([0-9]+)",
        parts[0],
    )
    if not integral:
        return None
    lower = integral.group(1).translate(SUBSCRIPT_DIGITS)
    upper = r"\infty" if integral.group(2) == "∞" else integral.group(2)
    exponent = _unicode_math_exponent(integral.group(3))
    root = r"\pi" if integral.group(4) == "π" else integral.group(4)
    chemical = _unicode_chemical_equation(parts[1])
    if exponent is None or chemical is None:
        return None
    return (
        rf"\int_{lower}^{upper} e^{{{exponent}}}\,dx="
        rf"\frac{{\sqrt{{{root}}}}}{{{integral.group(5)}}}; {chemical}"
    )


def _attach_unicode_formula_semantics(blocks: list[dict[str, Any]]) -> int:
    attached = 0
    for block in blocks:
        if block.get("type") != "paragraph" or block.get("suppressed"):
            continue
        text = str(block.get("text") or "")
        latex = _unicode_formula_semantics(text)
        if latex is None:
            continue
        block["inline_formulas"] = [latex]
        block["markdown"] = f"{text}\n\n\\({latex}\\)"
        block["formula_semantics"] = {
            "latex": latex,
            "source": "deterministic-unicode-math-chemistry-parser",
        }
        block["provenance"]["formula_semantics"] = (
            "deterministic-unicode-math-chemistry-parser"
        )
        attached += 1
    return attached


def _repair_formula_blocks(blocks: list[dict[str, Any]]) -> None:
    """Apply only high-confidence repairs to structurally incomplete LaTeX."""
    for block in blocks:
        if block.get("type") != "formula":
            continue
        source = str(block.get("latex") or "")
        repaired, count = re.subn(
            r"=\s*\^\s*\{\s*([+-]?\d+)\s*/\s*([+-]?\d+)\s*\}",
            lambda match: (
                rf"= \frac{{{match.group(1)}}}{{{match.group(2)}}}"
            ),
            source,
        )
        repairs = ["rhs-orphan-exponent-to-fraction"] if count else []
        repaired, syntax_repairs = repair_formula_syntax(repaired)
        repairs.extend(syntax_repairs)
        if not repairs or repaired == source:
            continue
        block["latex_source"] = source
        block["latex"] = repaired
        block["markdown"] = f"\\[\n{repaired}\n\\]"
        block["formula_repairs"] = repairs
        provenance = block.get("provenance")
        if isinstance(provenance, dict):
            provenance["formula_normalization"] = "deterministic-repair"


def _repair_inline_formula_syntax(blocks: list[dict[str, Any]]) -> None:
    """Apply the same high-confidence syntax repairs to inline math spans.

    Inline formulas live inside paragraph/table markdown rather than in a
    dedicated ``formula`` block, so the block-only repair pass would otherwise
    leave harmless LaTeX escaping defects (for example literal underscores in
    ``\\text{...}``) to the KaTeX validator.
    """
    def repair_value(value: object) -> tuple[object, list[str]]:
        if not isinstance(value, str) or not value:
            return value, []
        repairs: list[str] = []

        def replace(match: re.Match[str]) -> str:
            source = str(match.group(1) or match.group(2) or "")
            repaired, transforms = repair_formula_syntax(source)
            if repaired == source:
                return match.group(0)
            repairs.extend(transforms)
            punctuation = repaired[-1:] if repaired[-1:] in "?!.,;:" else ""
            math_payload = repaired[:-1].rstrip() if punctuation else repaired
            if match.group(1) is not None:
                return f"${math_payload}${punctuation}"
            return rf"\({math_payload}\){punctuation}"

        repaired = INLINE_MATH.sub(replace, value)
        # Outside math, Paddle sometimes emits the literal OCR sequence
        # ``\\nto`` in table cells (for example ``+.20\\nto 157.78``).
        # Repair only the text outside inline delimiters; inside math the
        # formula repair above deliberately produces ``\\to``.
        cursor = 0
        chunks: list[str] = []
        for match in INLINE_MATH.finditer(repaired):
            chunks.append(
                re.sub(
                    r"(?<!\s)\\nto\b",
                    " to",
                    re.sub(r"(?<=\s)\\nto\b", "to", repaired[cursor : match.start()]),
                )
            )
            chunks.append(match.group(0))
            cursor = match.end()
        chunks.append(
            re.sub(
                r"(?<!\s)\\nto\b",
                " to",
                re.sub(r"(?<=\s)\\nto\b", "to", repaired[cursor:]),
            )
        )
        repaired = "".join(chunks)
        if repaired != value:
            if "\\nto" in value and "to" in repaired:
                repairs.append("repair-ocr-n-to-text")
            return repaired, repairs
        return value, []

    for block in blocks:
        block_repairs: list[str] = []
        markdown, repairs = repair_value(block.get("markdown"))
        if markdown != block.get("markdown"):
            block["markdown"] = markdown
            block_repairs.extend(repairs)
        table = block.get("table")
        if isinstance(table, dict):
            cells = table.get("cells")
            if isinstance(cells, list):
                for row in cells:
                    if not isinstance(row, list):
                        continue
                    for index, cell in enumerate(row):
                        repaired_cell, repairs = repair_value(cell)
                        if repaired_cell != cell:
                            row[index] = repaired_cell
                            block_repairs.extend(repairs)
            spans = table.get("spans")
            if isinstance(spans, list):
                for span in spans:
                    if not isinstance(span, dict) or "text" not in span:
                        continue
                    repaired_span, repairs = repair_value(span.get("text"))
                    if repaired_span != span.get("text"):
                        span["text"] = repaired_span
                        block_repairs.extend(repairs)
            for field in ("markdown", "tsv"):
                repaired_table_value, repairs = repair_value(table.get(field))
                if repaired_table_value != table.get(field):
                    table[field] = repaired_table_value
                    block_repairs.extend(repairs)
        if not block_repairs:
            continue
        block["inline_formula_repairs"] = block_repairs
        provenance = block.get("provenance")
        if isinstance(provenance, dict):
            provenance["formula_normalization"] = "deterministic-inline-repair"


def _attach_formula_visual_fallbacks(
    source: Path,
    raw_root: Path | None,
    blocks: list[dict[str, Any]],
) -> int:
    """Crop source evidence for specialist formulas that remain malformed."""
    if raw_root is None or source.suffix.lower() != ".pdf":
        return 0
    selected = [
        block
        for block in blocks
        if block.get("type") == "formula"
        and formula_renderability_risks(str(block.get("latex") or ""))
    ]
    if not selected:
        return 0
    import pypdfium2 as pdfium

    output_root = raw_root / "formula-visual-fallback"
    output_root.mkdir(parents=True, exist_ok=True)
    pdf = pdfium.PdfDocument(str(source))
    attached = 0
    try:
        for block in selected:
            page_number = int(block.get("page") or 0)
            bbox = block.get("bbox")
            provenance = block.get("provenance")
            if (
                page_number < 1
                or page_number > len(pdf)
                or not isinstance(bbox, list)
                or len(bbox) != 4
                or not isinstance(provenance, dict)
            ):
                continue
            source_width = provenance.get("source_page_width")
            source_height = provenance.get("source_page_height")
            if not isinstance(source_width, (int, float)) or not isinstance(
                source_height, (int, float)
            ):
                continue
            page = pdf[page_number - 1]
            bitmap = page.render(scale=220 / 72)
            image = bitmap.to_pil()
            padding = 8
            left = max(0, round(float(bbox[0]) * image.width / source_width) - padding)
            top = max(0, round(float(bbox[1]) * image.height / source_height) - padding)
            right = min(
                image.width,
                round(float(bbox[2]) * image.width / source_width) + padding,
            )
            bottom = min(
                image.height,
                round(float(bbox[3]) * image.height / source_height) + padding,
            )
            if right <= left or bottom <= top:
                bitmap.close()
                page.close()
                continue
            destination = output_root / f"{block['id']}-source.png"
            cropped = image.crop((left, top, right, bottom))
            cropped.save(destination, format="PNG")
            digest = hashlib.sha256(destination.read_bytes()).hexdigest()
            block["formula_visual_fallback"] = {
                "source_asset": f"formula-visual-fallback/{destination.name}",
                "sha256": digest,
                "page": page_number,
                "dpi": 220,
                "pixel_width": cropped.width,
                "pixel_height": cropped.height,
                "alt": (
                    f"Source PDF page {page_number} formula crop; "
                    "automatic LaTeX candidate requires review"
                ),
                "selection_reason": (
                    "residual-formula-structural-failure"
                    if formula_structure_errors(str(block.get("latex") or ""))
                    else "residual-formula-renderability-risk"
                ),
                "renderability_risks": formula_renderability_risks(
                    str(block.get("latex") or "")
                ),
                "gold_used": False,
            }
            provenance["formula_visual_fallback"] = (
                "source-pdf-crop-non-scoring-presentation-fallback"
            )
            block["requires_review"] = True
            attached += 1
            bitmap.close()
            page.close()
    finally:
        pdf.close()
    return attached


def _table_natural_language(block: dict[str, Any]) -> tuple[str, bool]:
    table = block.get("table")
    cells = table.get("cells") if isinstance(table, dict) else None
    if not isinstance(cells, list) or not cells:
        caption = _plain_text(block.get("caption"))
        return (
            (f"表格：{caption}" if caption else "表格内容未成功结构化。"),
            False,
        )
    row_count = len(cells)
    column_count = max((len(row) for row in cells if isinstance(row, list)), default=0)
    parts = [f"表格，共 {row_count} 行、{column_count} 列。"]
    caption = _plain_text(block.get("caption"))
    if caption:
        parts.append(f"标题：{caption}。")
    for index, row in enumerate(cells, 1):
        if isinstance(row, list):
            parts.append(
                f"第 {index} 行：" + "；".join(_plain_text(cell) for cell in row) + "。"
            )
    return "".join(parts), bool(column_count)


def _attach_natural_language(blocks: list[dict[str, Any]]) -> None:
    """Add an auditable narration layer without replacing extracted facts."""
    for block in blocks:
        source_requires_review = bool(block.get("requires_review"))
        block_type = block.get("type")
        inline_formulas = _inline_formulas(block.get("markdown"))
        if inline_formulas:
            block["inline_formulas"] = inline_formulas
        complete = True
        requires_review = False
        source = "extracted"
        text = ""
        if block_type in {"heading", "paragraph", "list", "quote", "code"}:
            text, complete = _naturalize_inline_math(
                str(block.get("markdown") or block.get("text") or "")
            )
            requires_review = not complete or "\ufffd" in text
        elif block_type == "formula":
            text, complete = _formula_natural_language(str(block.get("latex") or ""))
            source = "derived"
            requires_review = not complete or bool(block.get("formula_repairs"))
        elif block_type == "image":
            image = block.get("image")
            caption = (
                _plain_text(image.get("caption"))
                if isinstance(image, dict)
                else ""
            )
            description = _plain_text(block.get("description"))
            embedded = _plain_text(block.get("embedded_text"))
            parts = []
            if caption:
                parts.append(f"图片题注：{caption}。")
            if description and description != caption:
                parts.append(f"图片内容：{description}。")
            if embedded and embedded not in {caption, description}:
                parts.append(f"图片内文字：{embedded}。")
            text = "".join(parts) or f"第 {block.get('page')} 页的图片，缺少内容描述。"
            complete = bool(description)
            source = "model" if description else ("caption" if caption else "unavailable")
            requires_review = True
        elif block_type == "table":
            text, complete = _table_natural_language(block)
            source = "derived"
            requires_review = not complete
        else:
            text = str(block.get("text") or "")
        requires_review = requires_review or source_requires_review
        block["natural_language"] = {
            "text": re.sub(r"\s+", " ", text).strip(),
            "source": source,
            "complete": complete,
            "requires_review": requires_review,
        }


def _bbox(value: object) -> list[float] | None:
    if (
        isinstance(value, list)
        and len(value) == 4
        and all(isinstance(item, (int, float)) for item in value)
    ):
        result = [float(item) for item in value]
        if result[0] <= result[2] and result[1] <= result[3]:
            return result
    if isinstance(value, dict) and all(key in value for key in ("l", "b", "r", "t")):
        return _bbox([value["l"], value["b"], value["r"], value["t"]])
    return None


def _confidence(item: dict[str, Any]) -> tuple[float | None, str]:
    for key in ("score", "confidence"):
        value = item.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric = float(value)
            if 0 <= numeric <= 1:
                return numeric, "model"
    return None, "unavailable"


class _TableHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[dict[str, Any]]] = []
        self.current_row: list[dict[str, Any]] | None = None
        self.current_cell: dict[str, Any] | None = None
        self.cell_depth = 0

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        lowered = tag.lower()
        if lowered == "tr":
            self.current_row = []
        elif lowered in {"td", "th"} and self.current_row is not None:
            values = {key.lower(): value for key, value in attrs}
            self.current_cell = {
                "text": [],
                "row_span": max(1, int(values.get("rowspan") or 1)),
                "column_span": max(1, int(values.get("colspan") or 1)),
                "header": lowered == "th",
            }
            self.cell_depth = 1
        elif self.current_cell is not None:
            self.cell_depth += 1
            if lowered in {"br", "p", "div", "li"}:
                self.current_cell["text"].append(" ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"td", "th"} and self.current_cell is not None:
            value = " ".join("".join(self.current_cell["text"]).split())
            self.current_cell["text"] = value
            assert self.current_row is not None
            self.current_row.append(self.current_cell)
            self.current_cell = None
            self.cell_depth = 0
        elif lowered == "tr" and self.current_row is not None:
            if self.current_row:
                self.rows.append(self.current_row)
            self.current_row = None
        elif self.current_cell is not None and self.cell_depth:
            self.cell_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.current_cell is not None:
            self.current_cell["text"].append(data)


def _table_structure(value: object) -> dict[str, Any]:
    body = value if isinstance(value, str) else ""
    parser = _TableHTMLParser()
    if body:
        try:
            parser.feed(body)
        except (ValueError, AssertionError):
            parser.rows = []
    occupied: dict[tuple[int, int], bool] = {}
    values: dict[tuple[int, int], str] = {}
    spans: list[dict[str, Any]] = []
    max_column = 0
    for row_index, row in enumerate(parser.rows):
        column = 0
        for cell in row:
            while occupied.get((row_index, column)):
                column += 1
            row_span = int(cell["row_span"])
            column_span = int(cell["column_span"])
            text = str(cell["text"])
            values[(row_index, column)] = text
            spans.append(
                {
                    "row": row_index,
                    "column": column,
                    "row_span": row_span,
                    "column_span": column_span,
                    "text": text,
                    "header": bool(cell.get("header")),
                }
            )
            for row_offset in range(row_span):
                for column_offset in range(column_span):
                    occupied[(row_index + row_offset, column + column_offset)] = True
                    values.setdefault(
                        (row_index + row_offset, column + column_offset), ""
                    )
            column += column_span
            max_column = max(max_column, column)
    row_count = max((row for row, _ in occupied), default=-1) + 1
    cells = [
        [values.get((row, column), "") for column in range(max_column)]
        for row in range(row_count)
    ]
    markdown = ""
    if cells:
        escaped = [
            [item.replace("|", "\\|").replace("\n", " ") for item in row]
            for row in cells
        ]
        markdown_rows = [
            "| " + " | ".join(row) + " |"
            for row in escaped
        ]
        markdown_rows.insert(
            1, "| " + " | ".join("---" for _ in range(max_column)) + " |"
        )
        markdown = "\n".join(markdown_rows)
    tsv = "\n".join("\t".join(item.replace("\t", " ") for item in row) for row in cells)
    return {"cells": cells, "markdown": markdown, "tsv": tsv, "spans": spans}


def _source_asset(
    raw_root: Path | None, structured_parent: Path, relative_value: object
) -> str | None:
    if raw_root is None or not isinstance(relative_value, str) or not relative_value:
        return None
    candidate = (structured_parent / relative_value).resolve()
    resolved_root = raw_root.resolve()
    if candidate.is_file() and resolved_root in candidate.parents:
        return candidate.relative_to(resolved_root).as_posix()
    return None


def _base_block(
    *,
    block_id: str,
    block_type: str,
    page: int,
    reading_order: int,
    item: dict[str, Any],
    framework: str,
    version: str,
    mode: str,
) -> dict[str, Any]:
    confidence, confidence_source = _confidence(item)
    return {
        "id": block_id,
        "type": block_type,
        "page": page,
        "reading_order": reading_order,
        "confidence": confidence,
        "confidence_source": confidence_source,
        "bbox": _bbox(item.get("bbox")),
        "provenance": {
            "framework": framework,
            "framework_version": version,
            "mode": mode,
            "page": page,
            "raw_type": str(item.get("type") or item.get("label") or "unknown"),
        },
    }


def _normalize_mineru(
    value: list[dict[str, Any]],
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    page_counts: dict[int, int] = defaultdict(int)
    for item in value:
        if not isinstance(item, dict):
            continue
        raw_type = str(item.get("type", "text")).lower()
        if raw_type in SKIPPED_MINERU_TYPES:
            continue
        page = int(item.get("page_idx", 0)) + 1
        page_counts[page] += 1
        block_id = f"p{page}-b{page_counts[page]}"
        block_type = "paragraph"
        if raw_type == "text" and isinstance(item.get("text_level"), int):
            block_type = "heading"
        elif raw_type == "title":
            block_type = "heading"
        elif raw_type in {"equation", "formula", "interline_equation"}:
            block_type = "formula"
        elif raw_type in {"image", "chart"}:
            block_type = "image"
        elif raw_type == "table":
            block_type = "table"
        elif raw_type == "list":
            block_type = "list"
        elif raw_type in {"code", "code_block"}:
            block_type = "code"
        block = _base_block(
            block_id=block_id,
            block_type=block_type,
            page=page,
            reading_order=len(blocks),
            item=item,
            framework="mineru",
            version=version,
            mode=mode,
        )
        if raw_type == "page_footnote":
            block["semantic_role"] = "footnote"
        if block_type in {"heading", "paragraph", "code"}:
            text = _plain_text(item.get("text") or item.get("content"))
            block["text"] = text
            if block_type == "heading":
                block["level"] = max(
                    1, min(int(item.get("text_level") or 1), 6)
                )
            block["markdown"] = (
                f"{'#' * int(block.get('level') or 1)} {text}"
                if block_type == "heading"
                else text
            )
        elif block_type == "list":
            raw_items = item.get("list_items")
            list_items = (
                [_plain_text(entry).lstrip("•- ").strip() for entry in raw_items]
                if isinstance(raw_items, list)
                else [_plain_text(item.get("text"))]
            )
            list_items = [entry for entry in list_items if entry]
            block["text"] = "\n".join(list_items)
            block["markdown"] = "\n".join(f"- {entry}" for entry in list_items)
            block["items"] = list_items
        elif block_type == "formula":
            latex = _latex(item.get("latex") or item.get("text"))
            block["latex"] = latex
            block["markdown"] = f"\\[\n{latex}\n\\]"
        elif block_type == "image":
            captions = item.get("image_caption") or item.get("chart_caption") or []
            caption = " ".join(
                _plain_text(entry) for entry in captions if _plain_text(entry)
            )
            content = item.get("content")
            description = (
                _plain_text(content)
                if isinstance(content, str) and content.strip()
                else ""
            )
            _attach_mineru_image_metadata(
                block,
                page=page,
                caption=caption,
                description=description,
                prefer_description_for_alt=False,
            )
            source_asset = _source_asset(
                raw_root, structured_parent, item.get("img_path")
            )
            if source_asset:
                block["provenance"]["source_asset"] = source_asset
            if isinstance(content, str) and content.strip():
                block["markdown"] = content.strip()
        elif block_type == "table":
            block["table"] = _table_structure(item.get("table_body"))
            captions = item.get("table_caption") or []
            caption = " ".join(
                _plain_text(entry) for entry in captions if _plain_text(entry)
            )
            if caption:
                block["caption"] = caption
            source_asset = _source_asset(
                raw_root, structured_parent, item.get("img_path")
            )
            if source_asset:
                block["provenance"]["source_asset"] = source_asset
        blocks.append(block)
    return blocks


def _rich_content(value: object) -> tuple[str, str]:
    if isinstance(value, str):
        return _plain_text(value), value.strip()
    if isinstance(value, list):
        if all(isinstance(item, dict) and "type" in item for item in value):
            return _rich_spans(value)
        plain_parts: list[str] = []
        markdown_parts: list[str] = []
        for item in value:
            plain, markdown = _rich_content(item)
            if plain:
                plain_parts.append(plain)
            if markdown:
                markdown_parts.append(markdown)
        return " ".join(plain_parts), " ".join(markdown_parts)
    if isinstance(value, dict):
        for key in (
            "item_content",
            "paragraph_content",
            "title_content",
            "page_footnote_content",
            "content",
            "text",
        ):
            if key in value:
                return _rich_content(value[key])
    return "", ""


def _normalize_mineru_v2(
    pages: list[Any],
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for page_index, page_items in enumerate(pages, 1):
        if not isinstance(page_items, list):
            continue
        page_count = 0
        for item in page_items:
            if not isinstance(item, dict):
                continue
            raw_type = str(item.get("type") or "paragraph").lower()
            if raw_type in SKIPPED_MINERU_TYPES:
                continue
            page_count += 1
            content = item.get("content")
            content_dict = content if isinstance(content, dict) else {}
            if raw_type == "title":
                block_type = "heading"
            elif raw_type in {"equation", "equation_interline", "interline_equation"}:
                block_type = "formula"
            elif raw_type in {"image", "chart"}:
                block_type = "image"
            elif raw_type == "table":
                block_type = "table"
            elif raw_type in {"list", "index", "ref_text"}:
                block_type = "list"
            elif raw_type in {"code", "algorithm"}:
                block_type = "code"
            else:
                block_type = "paragraph"
            block_id = f"p{page_index}-b{page_count}"
            block = _base_block(
                block_id=block_id,
                block_type=block_type,
                page=page_index,
                reading_order=len(blocks),
                item=item,
                framework="mineru",
                version=version,
                mode=mode,
            )
            block["provenance"]["structured_format"] = "content_list_v2"
            if raw_type in {"page_footnote", "page_aside_text"}:
                block["semantic_role"] = (
                    "footnote" if raw_type == "page_footnote" else "aside"
                )
            if block_type == "heading":
                text, markdown = _rich_content(content_dict.get("title_content"))
                level = max(1, min(int(content_dict.get("level") or 1), 6))
                block.update(
                    {
                        "text": text,
                        "level": level,
                        "markdown": f"{'#' * level} {markdown or text}",
                    }
                )
            elif block_type == "paragraph":
                span_value = (
                    content_dict.get("paragraph_content")
                    or content_dict.get("page_footnote_content")
                    or content_dict.get("page_aside_text_content")
                    or content
                )
                text, markdown = _rich_content(span_value)
                block.update({"text": text, "markdown": markdown or text})
            elif block_type == "formula":
                latex = _latex(
                    content_dict.get("math_content")
                    or content_dict.get("content")
                    or content
                )
                block.update({"latex": latex, "markdown": f"\\[\n{latex}\n\\]"})
                image_source = content_dict.get("image_source")
                path = (
                    image_source.get("path")
                    if isinstance(image_source, dict)
                    else None
                )
                source_asset = _source_asset(raw_root, structured_parent, path)
                if source_asset:
                    block["provenance"]["source_asset"] = source_asset
            elif block_type == "list":
                raw_items = content_dict.get("list_items")
                items: list[str] = []
                markdown_items: list[str] = []
                if isinstance(raw_items, list):
                    for raw_item in raw_items:
                        text, markdown = _rich_content(raw_item)
                        if text:
                            items.append(text)
                            markdown_items.append(markdown or text)
                block.update(
                    {
                        "items": items,
                        "text": "\n".join(items),
                        "markdown": "\n".join(
                            f"- {item}" for item in markdown_items
                        ),
                    }
                )
            elif block_type == "image":
                caption, _ = _rich_content(
                    content_dict.get("image_caption")
                    or content_dict.get("chart_caption")
                )
                footnotes, _ = _rich_content(
                    content_dict.get("image_footnote")
                    or content_dict.get("chart_footnote")
                )
                description = _plain_text(content_dict.get("content"))
                image_source = content_dict.get("image_source")
                path = (
                    image_source.get("path")
                    if isinstance(image_source, dict)
                    else None
                )
                _attach_mineru_image_metadata(
                    block,
                    page=page_index,
                    caption=caption,
                    description=description,
                    prefer_description_for_alt=True,
                )
                if footnotes:
                    block["footnotes"] = [footnotes]
                sub_type = item.get("sub_type")
                if isinstance(sub_type, str) and sub_type:
                    block["semantic_role"] = sub_type
                source_asset = _source_asset(raw_root, structured_parent, path)
                if source_asset:
                    block["provenance"]["source_asset"] = source_asset
            elif block_type == "table":
                table_html = content_dict.get("html") or content_dict.get("table_body")
                block["table"] = _table_structure(table_html)
                caption, _ = _rich_content(content_dict.get("table_caption"))
                footnotes, _ = _rich_content(content_dict.get("table_footnote"))
                if caption:
                    block["caption"] = caption
                if footnotes:
                    block["footnotes"] = [footnotes]
                image_source = content_dict.get("image_source")
                path = (
                    image_source.get("path")
                    if isinstance(image_source, dict)
                    else None
                )
                source_asset = _source_asset(raw_root, structured_parent, path)
                if source_asset:
                    block["provenance"]["source_asset"] = source_asset
            elif block_type == "code":
                body = (
                    content_dict.get("code_content")
                    or content_dict.get("algorithm_content")
                    or content
                )
                text, markdown = _rich_content(body)
                block.update({"text": text, "markdown": markdown or text})
                language = content_dict.get("code_language")
                if isinstance(language, str) and language:
                    block["language"] = language
            blocks.append(block)
    return blocks


def _iter_dicts(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_dicts(child)


def _docling_ref(value: dict[str, Any], reference: object) -> dict[str, Any] | None:
    if not isinstance(reference, dict):
        return None
    path = reference.get("$ref")
    if not isinstance(path, str) or not path.startswith("#/"):
        return None
    current: Any = value
    for component in path[2:].split("/"):
        if isinstance(current, list) and component.isdigit():
            index = int(component)
            if index >= len(current):
                return None
            current = current[index]
        elif isinstance(current, dict):
            current = current.get(component)
        else:
            return None
    return current if isinstance(current, dict) else None


def _docling_table(item: dict[str, Any]) -> dict[str, Any]:
    data = item.get("data")
    table_cells = data.get("table_cells") if isinstance(data, dict) else None
    if not isinstance(table_cells, list):
        return {"cells": [], "markdown": "", "tsv": "", "spans": []}
    spans: list[dict[str, Any]] = []
    max_row = 0
    max_column = 0
    for cell in table_cells:
        if not isinstance(cell, dict):
            continue
        row = int(cell.get("start_row_offset_idx") or 0)
        column = int(cell.get("start_col_offset_idx") or 0)
        row_span = max(1, int(cell.get("row_span") or 1))
        column_span = max(1, int(cell.get("col_span") or 1))
        spans.append(
            {
                "row": row,
                "column": column,
                "row_span": row_span,
                "column_span": column_span,
                "text": _plain_text(cell.get("text")),
            }
        )
        max_row = max(max_row, row + row_span)
        max_column = max(max_column, column + column_span)
    cells = [["" for _ in range(max_column)] for _ in range(max_row)]
    for cell in spans:
        cells[cell["row"]][cell["column"]] = cell["text"]
    markdown = ""
    if cells:
        rows = [
            "| " + " | ".join(value.replace("|", "\\|") for value in row) + " |"
            for row in cells
        ]
        rows.insert(1, "| " + " | ".join("---" for _ in range(max_column)) + " |")
        markdown = "\n".join(rows)
    tsv = "\n".join("\t".join(row) for row in cells)
    return {"cells": cells, "markdown": markdown, "tsv": tsv, "spans": spans}


def _docling_reference_text(
    document: dict[str, Any], references: object
) -> list[str]:
    values: list[str] = []
    if not isinstance(references, list):
        return values
    for reference in references:
        item = _docling_ref(document, reference)
        if item:
            text = _plain_text(item.get("text") or item.get("orig"))
            if text:
                values.append(text)
    return values


def _docling_picture_description(item: dict[str, Any]) -> str:
    meta = item.get("meta")
    if isinstance(meta, dict):
        description = meta.get("description")
        if isinstance(description, dict):
            text = _plain_text(description.get("text"))
            if text:
                return text
        text = _plain_text(description)
        if text:
            return text
    annotations = item.get("annotations")
    if isinstance(annotations, list):
        for annotation in annotations:
            if not isinstance(annotation, dict):
                continue
            label = str(
                annotation.get("kind")
                or annotation.get("type")
                or annotation.get("label")
                or ""
            ).lower()
            if "description" not in label and "caption" not in label:
                continue
            text = _plain_text(
                annotation.get("text")
                or annotation.get("description")
                or annotation.get("content")
            )
            if text:
                return text
    return ""


def _normalize_docling(
    value: dict[str, Any],
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    page_counts: dict[int, int] = defaultdict(int)

    def add(item: dict[str, Any], *, list_items: list[str] | None = None) -> None:
        label = str(item.get("label") or "text").lower()
        if label in {"page_header", "page_footer"}:
            return
        provenance = item.get("prov")
        page = 1
        bbox_value: object = item.get("bbox")
        coord_origin = None
        if isinstance(provenance, list) and provenance and isinstance(
            provenance[0], dict
        ):
            page = int(provenance[0].get("page_no") or 1)
            bbox_value = provenance[0].get("bbox", bbox_value)
            bbox_object = provenance[0].get("bbox")
            if isinstance(bbox_object, dict):
                coord_origin = bbox_object.get("coord_origin")
        page_counts[page] += 1
        block_id = f"p{page}-b{page_counts[page]}"
        block_type = "paragraph"
        if label in {"section_header", "title"}:
            block_type = "heading"
        elif label in {"formula", "equation"}:
            block_type = "formula"
        elif label == "picture":
            block_type = "image"
        elif label == "table":
            block_type = "table"
        elif label in {"list", "list_item"} or list_items is not None:
            block_type = "list"
        elif label == "code":
            block_type = "code"
        normalized_item = dict(item)
        normalized_item["bbox"] = bbox_value
        block = _base_block(
            block_id=block_id,
            block_type=block_type,
            page=page,
            reading_order=len(blocks),
            item=normalized_item,
            framework="docling",
            version=version,
            mode=mode,
        )
        if coord_origin:
            block["provenance"]["coord_origin"] = str(coord_origin)
        if block_type == "heading":
            text = _plain_text(item.get("text") or item.get("orig"))
            level = max(1, min(int(item.get("level") or 1), 6))
            block.update(
                {"text": text, "level": level, "markdown": f"{'#' * level} {text}"}
            )
        elif block_type == "formula":
            latex = _latex(item.get("text") or item.get("orig"))
            block.update({"latex": latex, "markdown": f"\\[\n{latex}\n\\]"})
        elif block_type == "image":
            captions = _docling_reference_text(value, item.get("captions"))
            embedded_text = _docling_reference_text(value, item.get("children"))
            caption_set = set(captions)
            embedded_text = [item for item in embedded_text if item not in caption_set]
            caption = " ".join(captions)
            description = _docling_picture_description(item)
            image_value = item.get("image")
            uri = image_value.get("uri") if isinstance(image_value, dict) else None
            source_asset = _source_asset(raw_root, structured_parent, uri)
            block["image"] = {
                "asset_ref": f"asset-{block_id}",
                "alt": description or caption or f"Image on page {page}",
                "caption": caption,
            }
            if description:
                block["description"] = description
            if embedded_text:
                block["embedded_text"] = " ".join(embedded_text)
            footnotes = _docling_reference_text(value, item.get("footnotes"))
            if footnotes:
                block["footnotes"] = footnotes
            references = item.get("references")
            if isinstance(references, list) and references:
                block["relations"] = {
                    "references": [
                        reference.get("$ref")
                        for reference in references
                        if isinstance(reference, dict)
                        and isinstance(reference.get("$ref"), str)
                    ]
                }
            if source_asset:
                block["provenance"]["source_asset"] = source_asset
        elif block_type == "table":
            block["table"] = _docling_table(item)
            captions = _docling_reference_text(value, item.get("captions"))
            if captions:
                block["caption"] = " ".join(captions)
            footnotes = _docling_reference_text(value, item.get("footnotes"))
            if footnotes:
                block["footnotes"] = footnotes
        elif block_type == "list":
            items = list_items or [
                _plain_text(item.get("text") or item.get("orig"))
            ]
            items = [entry for entry in items if entry]
            block.update(
                {
                    "items": items,
                    "text": "\n".join(items),
                    "markdown": "\n".join(f"- {entry}" for entry in items),
                }
            )
        else:
            text = _plain_text(item.get("text") or item.get("orig"))
            block.update({"text": text, "markdown": text})
            if label == "caption":
                block["semantic_role"] = "caption"
        blocks.append(block)

    def visit(reference: object) -> None:
        item = _docling_ref(value, reference)
        if not item:
            return
        label = str(item.get("label") or "").lower()
        if label == "list":
            children = [
                _docling_ref(value, child)
                for child in item.get("children", [])
            ]
            list_items = [
                _plain_text(child.get("text") or child.get("orig"))
                for child in children
                if child
            ]
            first = next((child for child in children if child), item)
            add(first, list_items=list_items)
            return
        if label == "unspecified" and isinstance(item.get("children"), list):
            for child in item["children"]:
                visit(child)
            return
        add(item)

    body = value.get("body")
    if isinstance(body, dict) and isinstance(body.get("children"), list):
        for reference in body["children"]:
            visit(reference)
    return blocks


def _paddle_confidence_lookup(page: dict[str, Any]) -> dict[tuple[str, tuple[float, ...]], float]:
    result: dict[tuple[str, tuple[float, ...]], float] = {}
    layout = page.get("layout_det_res")
    boxes = layout.get("boxes") if isinstance(layout, dict) else None
    if not isinstance(boxes, list):
        return result
    for item in boxes:
        if not isinstance(item, dict):
            continue
        bbox = _bbox(item.get("coordinate") or item.get("bbox"))
        score = item.get("score")
        if (
            bbox is not None
            and isinstance(score, (int, float))
            and not isinstance(score, bool)
            and 0 <= float(score) <= 1
        ):
            result[(str(item.get("label") or "").lower(), tuple(bbox))] = float(score)
    return result


def _normalize_paddle_page(
    page_value: dict[str, Any],
    *,
    fallback_page: int,
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
    blocks: list[dict[str, Any]],
    framework: str = "paddleocr-vl",
) -> None:
    page = int(page_value.get("page_index", fallback_page - 1)) + 1
    parsing = page_value.get("parsing_res_list")
    if not isinstance(parsing, list):
        return
    confidences = _paddle_confidence_lookup(page_value)
    page_count = 0
    for raw_item in parsing:
        if not isinstance(raw_item, dict):
            continue
        label = str(raw_item.get("block_label") or "text").lower()
        if label in {
            "number",
            "footnote",
            "header",
            "header_image",
            "footer",
            "footer_image",
        }:
            continue
        content = raw_item.get("block_content")
        content_text = content if isinstance(content, str) else ""
        bbox = _bbox(raw_item.get("block_bbox"))
        normalized_item = dict(raw_item)
        normalized_item["type"] = label
        normalized_item["bbox"] = bbox
        score = confidences.get((label, tuple(bbox or [])))
        if score is not None:
            normalized_item["score"] = score
        if label in {
            "doc_title",
            "document_title",
            "paragraph_title",
            "section_title",
            "title",
            "heading",
        }:
            block_type = "heading"
        elif label in {"formula", "equation", "display_formula", "inline_formula"}:
            block_type = "formula"
        elif label in {"table", "table_figure"}:
            block_type = "table"
        elif label in {
            "image",
            "figure",
            "chart",
            "seal",
            "algorithm_figure",
        }:
            block_type = "image"
        elif "list" in label or label in {"reference", "contents"}:
            block_type = "list"
        elif "code" in label or "algorithm" in label:
            block_type = "code"
        else:
            block_type = "paragraph"
        page_count += 1
        block_id = f"p{page}-b{page_count}"
        block = _base_block(
            block_id=block_id,
            block_type=block_type,
            page=page,
            reading_order=len(blocks),
            item=normalized_item,
            framework=framework,
            version=version,
            mode=mode,
        )
        block["provenance"].update(
            {
                "structured_format": "parsing_res_list",
                "raw_block_id": raw_item.get("block_id"),
                "raw_block_order": raw_item.get("block_order"),
                "source_page_width": page_value.get("width"),
                "source_page_height": page_value.get("height"),
            }
        )
        for metadata_key in (
            "rich_spans",
            "link",
            "form_field",
            "direction",
            "caption",
            "formula_semantics",
            "route",
            "route_reason",
            "input_modality",
            "native_probe",
            "cross_page_table",
            "source_route",
            "native_source_bbox",
        ):
            metadata_value = raw_item.get(metadata_key)
            if metadata_value is not None:
                block[metadata_key] = metadata_value
        for page_metadata_key in (
            "route",
            "route_reason",
            "input_modality",
            "native_probe",
        ):
            page_metadata_value = page_value.get(page_metadata_key)
            if page_metadata_value is not None:
                block[page_metadata_key] = page_metadata_value
        if block_type == "heading":
            stripped = content_text.lstrip()
            markdown_level = len(stripped) - len(stripped.lstrip("#"))
            text = _plain_text(stripped.lstrip("#").strip())
            level = max(1, min(markdown_level or 1, 6))
            block.update(
                {"text": text, "level": level, "markdown": f"{'#' * level} {text}"}
            )
        elif block_type == "formula":
            latex = _latex(content_text)
            deterministic_latex = _unicode_formula_semantics(
                str(raw_item.get("block_content") or content_text)
            )
            if deterministic_latex:
                latex = deterministic_latex
                block["formula_semantics"] = {
                    "latex": deterministic_latex,
                    "source": "deterministic-unicode-math-chemistry-parser",
                    "selected": True,
                    "requires_review": False,
                }
            block["text"] = content_text
            block["source_text"] = content_text
            markdown_value = f"\\[\n{latex}\n\\]"
            if content_text.strip() and content_text.strip() != latex.strip():
                markdown_value = f"{content_text.strip()}\n\n{markdown_value}"
            block.update({"latex": latex, "markdown": markdown_value})
        elif block_type == "table":
            block["table"] = _table_structure(content_text)
            block["provenance"]["raw_content"] = content_text
        elif block_type == "image":
            description = _plain_text(content_text)
            block["image"] = {
                "asset_ref": f"asset-{block_id}",
                "alt": description or f"Image on page {page}",
                "caption": _plain_text(raw_item.get("caption"))
                if raw_item.get("caption")
                else "",
            }
            if description:
                block["description"] = description
            if label != "image":
                block["semantic_role"] = label
            path = (
                raw_item.get("img_path")
                or raw_item.get("image_path")
                or raw_item.get("block_image")
            )
            source_asset = _source_asset(
                raw_root, structured_parent, path
            )
            if source_asset:
                block["provenance"]["source_asset"] = source_asset
        elif block_type == "list":
            items = [
                _plain_text(line).lstrip("•-*0123456789. ").strip()
                for line in content_text.splitlines()
                if _plain_text(line)
            ]
            block.update(
                {
                    "items": items,
                    "text": "\n".join(items),
                    "markdown": "\n".join(f"- {item}" for item in items),
                }
            )
        else:
            text = _plain_text(content_text)
            markdown_value = content_text.strip() or text
            link = normalized_item.get("link")
            if isinstance(link, dict) and link.get("target"):
                link_text = str(link.get("text") or text)
                link_target = str(link.get("target") or "")
                markdown_value = f"[{link_text}]({link_target})"
            block.update({"text": text, "markdown": markdown_value})
        blocks.append(block)


def _normalize_paddle(
    value: dict[str, Any],
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
    framework: str = "paddleocr-vl",
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    page_values = value.get("paddleocr_vl_pages")
    if not isinstance(page_values, list):
        page_values = value.get("rapidocr_pages")
    if not isinstance(page_values, list):
        page_values = value.get("native_pdf_layout_pages")
    if not isinstance(page_values, list):
        page_values = value.get("hybrid_pdf_pages")
    if not isinstance(page_values, list):
        page_values = [value]
    page_values = [item for item in page_values if isinstance(item, dict)]
    page_values.sort(
        key=lambda item: (
            int(item["page_index"])
            if isinstance(item.get("page_index"), int)
            else 0
        )
    )
    for index, page_value in enumerate(page_values, 1):
        _normalize_paddle_page(
            page_value,
            fallback_page=index,
            structured_parent=structured_parent,
            raw_root=raw_root,
            version=version,
            mode=mode,
            blocks=blocks,
            framework=framework,
        )
    return blocks


def _opendataloader_table(item: dict[str, Any]) -> dict[str, Any]:
    values: dict[tuple[int, int], str] = {}
    occupied: set[tuple[int, int]] = set()
    spans: list[dict[str, Any]] = []
    max_row = 0
    max_column = 0
    rows = item.get("rows")
    if not isinstance(rows, list):
        rows = []
    for fallback_row, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        row_index = max(0, int(row.get("row number") or fallback_row + 1) - 1)
        cells = row.get("cells")
        if not isinstance(cells, list):
            continue
        next_column = 0
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            requested_column = int(cell.get("column number") or next_column + 1) - 1
            column_index = max(0, requested_column)
            while (row_index, column_index) in occupied:
                column_index += 1
            row_span = max(1, int(cell.get("row span") or 1))
            column_span = max(1, int(cell.get("column span") or 1))
            children = cell.get("kids")
            text_parts = []
            if isinstance(children, list):
                text_parts = [
                    _plain_text(child.get("content"))
                    for child in children
                    if isinstance(child, dict)
                ]
            text = " ".join(part for part in text_parts if part)
            if not text:
                text = _plain_text(cell.get("content"))
            values[(row_index, column_index)] = text
            spans.append(
                {
                    "row": row_index,
                    "column": column_index,
                    "row_span": row_span,
                    "column_span": column_span,
                    "text": text,
                }
            )
            for row_offset in range(row_span):
                for column_offset in range(column_span):
                    occupied.add(
                        (row_index + row_offset, column_index + column_offset)
                    )
            max_row = max(max_row, row_index + row_span)
            max_column = max(max_column, column_index + column_span)
            next_column = column_index + column_span
    cells = [
        [values.get((row, column), "") for column in range(max_column)]
        for row in range(max_row)
    ]
    escaped = [
        [entry.replace("|", "\\|").replace("\n", " ") for entry in row]
        for row in cells
    ]
    markdown = ""
    if escaped:
        markdown_rows = ["| " + " | ".join(row) + " |" for row in escaped]
        markdown_rows.insert(
            1,
            "| " + " | ".join("---" for _ in range(max_column)) + " |",
        )
        markdown = "\n".join(markdown_rows)
    return {
        "cells": cells,
        "markdown": markdown,
        "tsv": "\n".join("\t".join(row) for row in cells),
        "spans": spans,
    }


def _normalize_opendataloader(
    value: dict[str, Any],
    structured_parent: Path,
    raw_root: Path | None,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    page_counts: dict[int, int] = defaultdict(int)

    def base(item: dict[str, Any], block_type: str) -> dict[str, Any]:
        page = max(1, int(item.get("page number") or 1))
        page_counts[page] += 1
        block_id = f"p{page}-b{page_counts[page]}"
        normalized_item = dict(item)
        normalized_item["bbox"] = item.get("bounding box")
        block = _base_block(
            block_id=block_id,
            block_type=block_type,
            page=page,
            reading_order=len(blocks),
            item=normalized_item,
            framework="opendataloader-pdf",
            version=version,
            mode=mode,
        )
        style = {
            "font": item.get("font"),
            "font_size": item.get("font size"),
            "text_color": item.get("text color"),
            "pdfua_tag": item.get("pdfua_tag"),
        }
        style = {key: entry for key, entry in style.items() if entry is not None}
        if style:
            block["style"] = style
        block["provenance"]["coord_origin"] = "bottom-left"
        return block

    def add_image(
        item: dict[str, Any],
        *,
        description: str = "",
    ) -> dict[str, Any]:
        block = base(item, "image")
        page = int(block["page"])
        source_asset = _source_asset(
            raw_root,
            structured_parent,
            item.get("source"),
        )
        block["image"] = {
            "asset_ref": f"asset-{block['id']}",
            "alt": description or f"Image on page {page}",
            "caption": description,
        }
        if description:
            block["description"] = description
        if source_asset:
            block["provenance"]["source_asset"] = source_asset
        blocks.append(block)
        return block

    def add_list(item: dict[str, Any], entries: list[str]) -> None:
        cleaned = [
            re.sub(r"^\s*(?:\d+[.)]|[•*-])\s+", "", entry).strip()
            for entry in entries
            if entry.strip()
        ]
        block = base(item, "list")
        block.update(
            {
                "items": cleaned,
                "text": "\n".join(cleaned),
                "markdown": "\n".join(
                    f"{index}. {entry}"
                    for index, entry in enumerate(cleaned, 1)
                ),
            }
        )
        blocks.append(block)

    kids = value.get("kids")
    if not isinstance(kids, list):
        return blocks

    def semantic_items(items: list[Any]) -> Iterator[dict[str, Any]]:
        for candidate in items:
            if not isinstance(candidate, dict):
                continue
            candidate_type = str(
                candidate.get("type") or "paragraph"
            ).lower()
            nested = candidate.get("kids")
            if candidate_type in {
                "text block",
                "text_block",
                "group",
                "section",
            } and isinstance(nested, list):
                yield from semantic_items(nested)
                continue
            yield candidate

    for item in semantic_items(kids):
        if not isinstance(item, dict):
            continue
        raw_type = str(item.get("type") or "paragraph").lower()
        if raw_type == "image":
            add_image(item)
            continue
        if raw_type == "table":
            block = base(item, "table")
            block["table"] = _opendataloader_table(item)
            blocks.append(block)
            continue
        if raw_type == "list":
            list_items = item.get("list items")
            list_items = list_items if isinstance(list_items, list) else []
            captions = [
                _plain_text(entry.get("content"))
                for entry in list_items
                if isinstance(entry, dict)
            ]
            nested_images = [
                child
                for entry in list_items
                if isinstance(entry, dict)
                for child in (
                    entry.get("kids")
                    if isinstance(entry.get("kids"), list)
                    else []
                )
                if isinstance(child, dict)
                and str(child.get("type") or "").lower() == "image"
            ]
            previous_image = (
                blocks[-1]
                if blocks
                and blocks[-1].get("type") == "image"
                and blocks[-1].get("page")
                == max(1, int(item.get("page number") or 1))
                and not blocks[-1].get("description")
                else None
            )
            if (
                nested_images
                and previous_image is not None
                and len(captions) == len(nested_images) + 1
            ):
                previous_image["description"] = captions[0]
                previous_image["image"]["alt"] = captions[0]
                previous_image["image"]["caption"] = captions[0]
                for nested, caption in zip(nested_images, captions[1:]):
                    add_image(nested, description=caption)
                continue
            add_list(item, captions)
            for index, nested in enumerate(nested_images):
                description = captions[index] if index < len(captions) else ""
                add_image(nested, description=description)
            continue
        text = _plain_text(item.get("content"))
        if not text:
            continue
        if raw_type == "heading":
            block = base(item, "heading")
            level = max(1, min(int(item.get("heading level") or 1), 6))
            block.update(
                {
                    "text": text,
                    "level": level,
                    "markdown": f"{'#' * level} {text}",
                }
            )
        else:
            block = base(item, "paragraph")
            block.update({"text": text, "markdown": text})
            if text.casefold().startswith("footnote:"):
                block["semantic_role"] = "footnote"
        blocks.append(block)
    return blocks


def _normalize_infinity(
    value: Any,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    """Normalize Infinity-Parser2 JSON without discarding suppressed evidence."""
    if isinstance(value, list):
        page_values: list[dict[str, Any]] = [
            {"page_index": 0, "items": value}
        ]
    elif isinstance(value, dict) and isinstance(
        value.get("infinity_parser2_pages"), list
    ):
        page_values = [
            page
            for page in value["infinity_parser2_pages"]
            if isinstance(page, dict)
        ]
    else:
        return []

    blocks: list[dict[str, Any]] = []
    targets: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    pending_captions: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    caption_targets = {
        "figure_caption": "image",
        "table_caption": "table",
        "formula_caption": "formula",
    }

    def attach_caption(
        caption_block: dict[str, Any],
        target: dict[str, Any],
        target_type: str,
        text: str,
    ) -> None:
        if target_type == "image":
            target["image"]["caption"] = text
            target["image"]["alt"] = text
        else:
            target["caption"] = text
        caption_block["suppressed"] = True
        caption_block["suppression_reason"] = "caption-attached-to-target"
        caption_block["provenance"]["linked_to"] = target["id"]

    def target_has_caption(
        target: dict[str, Any],
        target_type: str,
    ) -> bool:
        if target_type == "image":
            image = target.get("image")
            return bool(
                isinstance(image, dict) and image.get("caption")
            )
        return bool(target.get("caption"))

    for fallback_page, page_value in enumerate(page_values, 1):
        page = int(page_value.get("page_index", fallback_page - 1)) + 1
        items = page_value.get("items")
        if not isinstance(items, list):
            continue
        page_count = 0
        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            category = str(raw_item.get("category") or "text").lower()
            content = raw_item.get("text")
            content_text = content if isinstance(content, str) else ""
            normalized_item = dict(raw_item)
            normalized_item["type"] = category
            page_count += 1
            block_id = f"p{page}-b{page_count}"
            if category == "title":
                block_type = "heading"
            elif category == "formula":
                block_type = "formula"
            elif category == "table":
                block_type = "table"
            elif category == "figure":
                block_type = "image"
            else:
                block_type = "paragraph"
            block = _base_block(
                block_id=block_id,
                block_type=block_type,
                page=page,
                reading_order=len(blocks),
                item=normalized_item,
                framework="infinity-parser2-flash",
                version=version,
                mode=mode,
            )
            block["provenance"].update(
                {
                    "structured_format": "infinity-parser2-json",
                    "bbox_coordinate_space": "normalized-1000",
                    "raw_category": category,
                }
            )
            if block_type == "heading":
                text = re.sub(
                    r"^\s*#{1,6}\s+",
                    "",
                    _plain_text(content_text),
                )
                block.update(
                    {
                        "text": text,
                        "level": 1,
                        "markdown": f"# {text}",
                    }
                )
            elif block_type == "formula":
                latex = _latex(content_text)
                block.update(
                    {
                        "latex": latex,
                        "latex_source": content_text,
                        "markdown": f"\\[\n{latex}\n\\]",
                    }
                )
            elif block_type == "table":
                block["table"] = _table_structure(content_text)
                block["provenance"]["raw_html"] = content_text
            elif block_type == "image":
                block["image"] = {
                    "asset_ref": f"asset-{block_id}",
                    "alt": "",
                    "caption": "",
                }
                block["description"] = ""
            else:
                text = _plain_text(content_text)
                block.update({"text": text, "markdown": content_text.strip() or text})
                if category in {"header", "footer"}:
                    block["semantic_role"] = category
                    block["suppressed"] = True
                    block["suppression_reason"] = "repeated-page-decoration-candidate"
                elif category in {
                    "page_footnote",
                    "figure_footnote",
                    "table_footnote",
                }:
                    block["semantic_role"] = category
                elif category in caption_targets:
                    block["semantic_role"] = category
                    target_type = caption_targets[category]
                    target = targets[page].get(target_type)
                    if (
                        target is not None
                        and text
                        and not target_has_caption(target, target_type)
                    ):
                        attach_caption(block, target, target_type, text)
                    elif text:
                        pending_captions[page][target_type] = block
            blocks.append(block)
            if block_type in {"image", "table", "formula"}:
                pending = pending_captions[page].pop(block_type, None)
                if pending is not None:
                    pending_text = str(pending.get("text") or "")
                    if pending_text:
                        attach_caption(
                            pending,
                            block,
                            block_type,
                            pending_text,
                        )
                targets[page][block_type] = block
    return blocks


def _normalize_generic(
    value: Any,
    framework: str,
    version: str,
    mode: str,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    page_counts: dict[int, int] = defaultdict(int)
    for item in _iter_dicts(value):
        text_value = item.get("text") or item.get("orig") or item.get("content")
        label = str(item.get("label") or item.get("type") or "text").lower()
        if not isinstance(text_value, str) or not text_value.strip():
            continue
        provenance = item.get("prov")
        page = 1
        bbox_value = item.get("bbox")
        if isinstance(provenance, list) and provenance and isinstance(provenance[0], dict):
            page = int(provenance[0].get("page_no", 1))
            bbox_value = provenance[0].get("bbox", bbox_value)
        page_counts[page] += 1
        block_id = f"p{page}-b{page_counts[page]}"
        if "heading" in label or "title" in label:
            block_type = "heading"
        elif "formula" in label or "equation" in label:
            block_type = "formula"
        elif "code" in label:
            block_type = "code"
        elif "list" in label:
            block_type = "list"
        elif "quote" in label:
            block_type = "quote"
        else:
            block_type = "paragraph"
        normalized_item = dict(item)
        normalized_item["bbox"] = bbox_value
        block = _base_block(
            block_id=block_id,
            block_type=block_type,
            page=page,
            reading_order=len(blocks),
            item=normalized_item,
            framework=framework,
            version=version,
            mode=mode,
        )
        text = _plain_text(text_value)
        if block_type == "formula":
            block["latex"] = _latex(text_value)
            block["markdown"] = f"\\[\n{block['latex']}\n\\]"
        else:
            block["text"] = text
            block["markdown"] = text
        if framework == "native-pdf-object" and item.get("requires_review"):
            block["requires_review"] = True
            block["provenance"]["recognition_warnings"] = list(
                item.get("recognition_warnings") or []
            )
        blocks.append(block)
    return blocks


def normalize_document(
    *,
    source: Path,
    framework: str,
    version: str,
    mode: str,
    structured_path: Path | None,
    markdown_path: Path | None,
    elapsed_seconds: float,
    run_id: str,
    raw_root: Path | None = None,
) -> dict[str, Any]:
    # The hybrid workflow deliberately keeps the primary adapter's raw output
    # under ``raw/primary``.  Reuse the resilient-local-pdf normalization and
    # fusion contract for that payload, while preserving the public workflow
    # name in the document-level recognition metadata.
    reported_framework = framework
    if framework == "hybrid-workflow":
        framework = "resilient-local-pdf"
        if raw_root is not None and (raw_root / "primary").is_dir():
            raw_root = raw_root / "primary"
    raw_value: Any = None
    if structured_path and structured_path.is_file():
        raw_value = read_json(structured_path)
    conversion_route: dict[str, Any] = {}
    if raw_root is not None and (raw_root / "conversion-route.json").is_file():
        conversion_route = read_json(raw_root / "conversion-route.json")
    if (
        framework == "mineru"
        and isinstance(raw_value, list)
        and raw_value
        and all(isinstance(page, list) for page in raw_value)
    ):
        blocks = _normalize_mineru_v2(
            raw_value,
            structured_path.parent,
            raw_root,
            version,
            mode,
        )
    elif framework == "mineru" and isinstance(raw_value, list):
        blocks = _normalize_mineru(
            raw_value,
            structured_path.parent,
            raw_root,
            version,
            mode,
        )
    elif (
        framework == "docling"
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("body"), dict)
    ):
        blocks = _normalize_docling(
            raw_value,
            structured_path.parent,
            raw_root,
            version,
            mode,
        )
    elif (
        framework == "resilient-local-pdf"
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("body"), dict)
    ):
        blocks = _normalize_docling(
            raw_value,
            structured_path.parent,
            raw_root,
            "2.115.0",
            "standard-accurate",
        )
    elif (
        framework in {
            "paddleocr-vl",
            "rapidocr",
            "native-pdf-layout",
            "native-ocr-hybrid",
            "resilient-local-pdf",
        }
        and isinstance(raw_value, dict)
        and (
            isinstance(raw_value.get("parsing_res_list"), list)
            or isinstance(raw_value.get("paddleocr_vl_pages"), list)
            or isinstance(raw_value.get("rapidocr_pages"), list)
            or isinstance(raw_value.get("native_pdf_layout_pages"), list)
            or isinstance(raw_value.get("hybrid_pdf_pages"), list)
        )
    ):
        blocks = _normalize_paddle(
            raw_value,
            structured_path.parent,
            raw_root,
            version,
            mode,
            framework=framework,
        )
    elif (
        framework in {"opendataloader-pdf", "resilient-local-pdf"}
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("kids"), list)
    ):
        blocks = _normalize_opendataloader(
            raw_value,
            structured_path.parent,
            raw_root,
            version,
            mode,
        )
    elif framework == "resilient-local-pdf" and raw_value is not None:
        blocks = _normalize_generic(
            raw_value,
            "native-pdf-object",
            "1.0.0",
            "born-digital-safe",
        )
    elif framework == "infinity-parser2-flash":
        blocks = _normalize_infinity(raw_value, version, mode)
    elif raw_value is not None:
        blocks = _normalize_generic(raw_value, framework, version, mode)
    else:
        markdown = (
            markdown_path.read_text(encoding="utf-8", errors="replace")
            if markdown_path and markdown_path.is_file()
            else ""
        )
        blocks = [
            {
                **_base_block(
                    block_id="p1-b1",
                    block_type="paragraph",
                    page=1,
                    reading_order=0,
                    item={},
                    framework=framework,
                    version=version,
                    mode=mode,
                ),
                "text": _plain_text(markdown),
                "markdown": markdown,
            }
        ]
    pdf_object_layer: dict[str, Any] | None = None
    if framework in {
        "opendataloader-pdf",
        "native-pdf-object",
        "resilient-local-pdf",
    }:
        extracted_object_layer = extract_pdf_object_layer(source)
        pdf_object_layer = apply_pdf_object_layer(
            source,
            blocks,
            extracted_object_layer,
        )
    native_text_coverage: dict[str, Any] | None = None
    if (
        framework == "resilient-local-pdf"
        and conversion_route.get("selected")
        in {"opendataloader-pdf", "hybrid-page-fusion"}
    ):
        native_text_coverage = apply_native_text_coverage_supplements(
            source,
            blocks,
        )
    page_fusion: dict[str, Any] | None = None
    if (
        framework == "resilient-local-pdf"
        and (
            conversion_route.get("page_fusion_completed") is True
            or conversion_route.get("scan_specialist_completed") is True
        )
        and raw_root is not None
    ):
        scan_pages = {
            int(page)
            for page in conversion_route.get("page_fusion_pages", [])
            if isinstance(page, int) or str(page).isdigit()
        }
        candidates = list(
            (raw_root / "paddle-scan-specialist").rglob(
                "_falconest_paddle_pages.json"
            )
        )
        if candidates and not scan_pages:
            candidate_value = read_json(max(candidates, key=lambda path: path.stat().st_mtime))
            scan_pages = {
                int(page.get("page_index", 0)) + 1
                for page in candidate_value.get("paddleocr_vl_pages", [])
                if isinstance(page, dict) and str(page.get("page_index", "")).isdigit()
            }
        if candidates and scan_pages:
            candidate_path = max(candidates, key=lambda path: path.stat().st_mtime)
            candidate_value = read_json(candidate_path)
            candidate_blocks = _normalize_paddle(
                candidate_value,
                candidate_path.parent,
                raw_root,
                "3.7.0",
                "paddle-vl-vllm",
            )
            fused_blocks = [
                block
                for block in candidate_blocks
                if block.get("page") in scan_pages
            ]
            for block in fused_blocks:
                block["semantic_role"] = "scan_page_fusion"
                block["requires_review"] = True
                block["provenance"]["fusion_policy"] = (
                    "replace-primary-blocks-on-gold-free-scan-candidate-page"
                )
            retained_blocks = [
                block for block in blocks if block.get("page") not in scan_pages
            ]
            dropped_primary_blocks = len(blocks) - len(retained_blocks)
            blocks[:] = sorted(
                [*retained_blocks, *fused_blocks],
                key=lambda block: (
                    int(block.get("page") or 0),
                    int(block.get("reading_order") or 0),
                ),
            )
            for reading_order, block in enumerate(blocks):
                block["reading_order"] = reading_order
            page_fusion = {
                "status": "COMPLETED",
                "scan_candidate_pages": sorted(scan_pages),
                "native_pages_retained": sorted(
                    {
                        int(block["page"])
                        for block in retained_blocks
                        if isinstance(block.get("page"), int)
                    }
                ),
                "paddle_blocks_added": len(fused_blocks),
                "primary_blocks_removed": dropped_primary_blocks,
                "gold_used": False,
                "requires_review": True,
                "claim_boundary": (
                    "Page substitution follows a native-text routing heuristic. It does not "
                    "prove page type, OCR semantics, reading order or cross-page continuity."
                ),
            }
    formula_specialist: dict[str, Any] | None = None
    if (
        framework == "resilient-local-pdf"
        and conversion_route.get("formula_specialist_completed") is True
        and raw_root is not None
    ):
        candidates = list(
            (raw_root / "paddle-formula-specialist").rglob(
                "_falconest_paddle_pages.json"
            )
        )
        if candidates:
            candidate_path = max(candidates, key=lambda path: path.stat().st_mtime)
            candidate_value = read_json(candidate_path)
            candidate_blocks = _normalize_paddle(
                candidate_value,
                candidate_path.parent,
                raw_root,
                "3.7.0",
                "paddle-vl-vllm",
            )
            formula_blocks = []
            for index, block in enumerate(
                (item for item in candidate_blocks if item.get("type") == "formula"),
                1,
            ):
                block["id"] = f"formula-specialist-{index}-{block['id']}"
                block["semantic_role"] = "formula_specialist_supplement"
                block["requires_review"] = True
                block["provenance"]["fusion_policy"] = (
                    "append-without-primary-replacement"
                )
                formula_blocks.append(block)
            if formula_blocks:
                additions = {
                    page: [
                        item for item in formula_blocks if item.get("page") == page
                    ]
                    for page in sorted(
                        {
                            int(item["page"])
                            for item in formula_blocks
                            if isinstance(item.get("page"), int)
                        }
                    )
                }
                merged: list[dict[str, Any]] = []
                inserted: set[int] = set()
                for index, block in enumerate(blocks):
                    merged.append(block)
                    page = block.get("page")
                    next_page = (
                        blocks[index + 1].get("page")
                        if index + 1 < len(blocks)
                        else None
                    )
                    if (
                        isinstance(page, int)
                        and page != next_page
                        and page in additions
                    ):
                        merged.extend(additions[page])
                        inserted.add(page)
                for page in sorted(set(additions) - inserted):
                    merged.extend(additions[page])
                blocks[:] = merged
                for reading_order, block in enumerate(blocks):
                    block["reading_order"] = reading_order
                formula_pages = {
                    int(item["page"])
                    for item in formula_blocks
                    if isinstance(item.get("page"), int)
                }
                marker_pattern = re.compile(r"⟦UNDECODABLE_GLYPH×(\d+)⟧")
                for block in blocks:
                    coverage_item = block.get("coverage_supplement")
                    if (
                        not isinstance(coverage_item, dict)
                        or block.get("page") not in formula_pages
                    ):
                        continue
                    unresolved = int(coverage_item.get("undecodable_glyphs") or 0)
                    if not unresolved:
                        continue
                    replacement = "⟦FORMULA_SPECIALIST_REFERENCE_BELOW⟧"
                    block["text"] = marker_pattern.sub(
                        replacement,
                        str(block.get("text") or ""),
                    )
                    block["markdown"] = marker_pattern.sub(
                        replacement,
                        str(block.get("markdown") or ""),
                    )
                    coverage_item["undecodable_glyphs"] = 0
                    coverage_item[
                        "glyphs_referenced_to_formula_specialist"
                    ] = unresolved
            formula_specialist = {
                "status": "COMPLETED",
                "framework": "paddleocr-vl",
                "version": "3.7.0",
                "mode": "paddle-vl-vllm",
                "formula_blocks_added": len(formula_blocks),
                "pages_with_formulas": len(
                    {
                        int(item["page"])
                        for item in formula_blocks
                        if isinstance(item.get("page"), int)
                    }
                ),
                "gold_used": False,
                "primary_content_replaced": False,
                "claim_boundary": (
                    "Formula candidates are appended for review; confidence and KaTeX "
                    "renderability do not prove visual or semantic equivalence."
                ),
            }
    _repair_formula_blocks(blocks)
    _repair_inline_formula_syntax(blocks)
    formula_visual_fallbacks = _attach_formula_visual_fallbacks(
        source,
        raw_root,
        blocks,
    )
    if formula_specialist is not None:
        formula_specialist["source_visual_fallbacks"] = formula_visual_fallbacks
    unicode_formula_semantics = _attach_unicode_formula_semantics(blocks)
    _attach_natural_language(blocks)
    undecodable_glyphs = sanitize_block_replacement_characters(blocks)
    document = {
        "schema_version": OUTPUT_PROTOCOL_VERSION,
        "run_id": run_id,
        "created_at": utc_now(),
        "source": {
            "file_name": source.name,
            "sha256": sha256_file(source),
            "size_bytes": source.stat().st_size,
            "page_count": _page_count(source),
        },
        "recognition": {
            "framework": reported_framework,
            "version": version,
            "mode": mode,
            "elapsed_seconds": round(elapsed_seconds, 3),
            "offline": True,
        },
        "transcription": {
            "fact_layer": "blocks",
            "natural_language_field": "blocks[].natural_language",
            "policy": "derived narration never replaces extracted facts",
            "deterministic_unicode_formula_semantics": unicode_formula_semantics,
            "undecodable_glyph_markers": undecodable_glyphs,
            "formula_visual_fallbacks": formula_visual_fallbacks,
        },
        "blocks": blocks,
    }
    if pdf_object_layer is not None:
        document["pdf_object_layer"] = pdf_object_layer
    if native_text_coverage is not None:
        document["native_text_coverage"] = native_text_coverage
    if page_fusion is not None:
        document["page_fusion"] = page_fusion
    if formula_specialist is not None:
        document["formula_specialist"] = formula_specialist
    if conversion_route:
        document["conversion_route"] = conversion_route
    if (
        framework in {"native-pdf-object", "resilient-local-pdf"}
        and isinstance(raw_value, dict)
        and isinstance(raw_value.get("facsimile"), dict)
    ):
        document["facsimile"] = raw_value["facsimile"]
    elif (
        framework == "resilient-local-pdf"
        and raw_root is not None
        and (raw_root / "facsimile-manifest.json").is_file()
    ):
        document["facsimile"] = read_json(raw_root / "facsimile-manifest.json")
    if (
        framework == "infinity-parser2-flash"
        and markdown_path is not None
        and markdown_path.is_file()
    ):
        document["rendering"] = {
            "preserve_primary_markdown": True,
            "primary_markdown": markdown_path.read_text(encoding="utf-8"),
            "primary_markdown_sha256": sha256_file(markdown_path),
            "source": "framework-postprocessed-output",
            "block_graph_alignment": "best-effort-raw-structured",
        }
    return document
