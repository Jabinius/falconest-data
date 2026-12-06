from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


PAGE_WIDTH, PAGE_HEIGHT = letter
MARGIN = 54


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _draw_wrapped(
    pdf: canvas.Canvas,
    text: str,
    *,
    x: float,
    y: float,
    width: float,
    font: str = "Helvetica",
    size: float = 11,
    leading: float = 15,
) -> float:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    pdf.setFont(font, size)
    for line in lines:
        pdf.drawString(x, y, line)
        y -= leading
    return y


def _draw_table(
    pdf: canvas.Canvas,
    rows: list[list[str]],
    *,
    x: float,
    y: float,
    widths: list[float],
    row_height: float = 28,
) -> float:
    total_width = sum(widths)
    for row_index, row in enumerate(rows):
        top = y - row_index * row_height
        pdf.setFillColor(HexColor("#e8eef7") if row_index == 0 else white)
        pdf.rect(x, top - row_height, total_width, row_height, fill=1, stroke=0)
        cursor = x
        for column_index, width in enumerate(widths):
            pdf.setStrokeColor(HexColor("#52616b"))
            pdf.rect(cursor, top - row_height, width, row_height, fill=0, stroke=1)
            pdf.setFillColor(black)
            pdf.setFont("Helvetica-Bold" if row_index == 0 else "Helvetica", 10)
            pdf.drawString(cursor + 7, top - 18, row[column_index])
            cursor += width
    return y - len(rows) * row_height


def _diagram(path: Path) -> None:
    image = Image.new("RGB", (900, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (70, 95, 340, 260), radius=24, fill="#dbeafe", outline="#2563eb", width=5
    )
    draw.rounded_rectangle(
        (560, 95, 830, 260), radius=24, fill="#dcfce7", outline="#16a34a", width=5
    )
    draw.line((355, 178, 545, 178), fill="#dc2626", width=12)
    draw.polygon([(545, 178), (505, 150), (505, 206)], fill="#dc2626")
    draw.text((145, 165), "BLUE INPUT", fill="#0f172a")
    draw.text((630, 165), "GREEN OUTPUT", fill="#0f172a")
    draw.text((335, 55), "DATA FLOW DIAGRAM", fill="#111827")
    image.save(path)


def _chart(path: Path) -> None:
    image = Image.new("RGB", (900, 430), "white")
    draw = ImageDraw.Draw(image)
    draw.line((90, 350, 840, 350), fill="#111827", width=4)
    draw.line((90, 55, 90, 350), fill="#111827", width=4)
    values = [("2024", 25), ("2025", 40), ("2026", 55)]
    colors = ["#60a5fa", "#34d399", "#f59e0b"]
    for index, ((label, value), color) in enumerate(zip(values, colors)):
        left = 180 + index * 210
        height = value * 4
        draw.rectangle((left, 350 - height, left + 110, 350), fill=color)
        draw.text((left + 34, 360), label, fill="#111827")
        draw.text((left + 44, 330 - height), str(value), fill="#111827")
    draw.text((310, 20), "ANNUAL OUTPUT", fill="#111827")
    image.save(path)


def _formula(path: Path) -> None:
    font_path = Path(r"C:\Windows\Fonts\cambria.ttc")
    if not font_path.is_file():
        raise FileNotFoundError(
            "Cambria is required to build the deterministic formula fixture."
        )
    image = Image.new("RGBA", (900, 180), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(font_path), 90)
    draw.text((30, 20), "∫₀¹ x² dx = ⅓", font=font, fill="#111827")
    image.save(path)


def _register_fonts() -> tuple[str, str]:
    font_path = Path(r"C:\Windows\Fonts\simhei.ttf")
    if font_path.is_file():
        pdfmetrics.registerFont(TTFont("FalconestCJK", str(font_path)))
        cjk_font = "FalconestCJK"
    else:
        cjk_font = "Helvetica"
    math_path = Path(r"C:\Windows\Fonts\cambria.ttf")
    if math_path.is_file():
        pdfmetrics.registerFont(TTFont("FalconestMath", str(math_path)))
        math_font = "FalconestMath"
    else:
        math_font = "Times-Roman"
    return cjk_font, math_font


def _draw_matrix_formula(
    pdf: canvas.Canvas,
    *,
    x: float,
    y: float,
    math_font: str,
) -> None:
    pdf.setFont(math_font, 16)
    pdf.drawString(x, y - 8, "Q =")
    matrix_x = x + 42
    matrix_width = 92
    matrix_height = 46
    pdf.setLineWidth(1.5)
    pdf.line(matrix_x, y + 12, matrix_x, y - matrix_height + 12)
    pdf.line(matrix_x, y + 12, matrix_x + 8, y + 12)
    pdf.line(matrix_x, y - matrix_height + 12, matrix_x + 8, y - matrix_height + 12)
    right = matrix_x + matrix_width
    pdf.line(right, y + 12, right, y - matrix_height + 12)
    pdf.line(right - 8, y + 12, right, y + 12)
    pdf.line(right - 8, y - matrix_height + 12, right, y - matrix_height + 12)
    pdf.drawCentredString(matrix_x + 27, y - 4, "0")
    pdf.drawCentredString(matrix_x + 67, y - 4, "-1")
    pdf.drawCentredString(matrix_x + 27, y - 27, "1")
    pdf.drawCentredString(matrix_x + 67, y - 27, "0")


def _build_born_digital(path: Path, assets: Path) -> None:
    cjk_font, math_font = _register_fonts()
    pdf = canvas.Canvas(
        str(path), pagesize=letter, pageCompression=1, invariant=1
    )
    pdf.setTitle("Falconest mixed-content benchmark")

    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(MARGIN, 730, "Mixed Content Benchmark")
    pdf.setFont(cjk_font, 12)
    pdf.drawString(MARGIN, 704, "English text with 中文混排 and deterministic ground truth")
    y = _draw_wrapped(
        pdf,
        "This born-digital page contains exact text, an inline formula E = mc², "
        "a display equation, and a structured table. The reading order is top to bottom.",
        x=MARGIN,
        y=665,
        width=PAGE_WIDTH - 2 * MARGIN,
    )
    pdf.setFillColor(HexColor("#f8fafc"))
    pdf.roundRect(MARGIN, y - 76, PAGE_WIDTH - 2 * MARGIN, 58, 8, fill=1, stroke=0)
    pdf.setFillColor(black)
    pdf.drawImage(
        str(assets / "formula.png"),
        PAGE_WIDTH / 2 - 150,
        y - 68,
        width=300,
        height=60,
        preserveAspectRatio=True,
        anchor="c",
        mask="auto",
    )
    pdf.setFont("Helvetica", 9)
    pdf.drawRightString(PAGE_WIDTH - MARGIN - 8, y - 68, "(Equation 1)")
    _draw_table(
        pdf,
        [["Model", "Text score", "Formula score"], ["A", "98", "91"], ["B", "96", "95"]],
        x=MARGIN,
        y=y - 115,
        widths=[170, 160, 160],
    )
    pdf.setFont("Helvetica-Oblique", 9)
    pdf.drawString(MARGIN, 48, "Page 1 footer - should not enter the main reading flow.")
    pdf.showPage()

    pdf.setFont("Helvetica-Bold", 20)
    pdf.drawString(MARGIN, 735, "Figures, chart data, and cross references")
    _draw_wrapped(
        pdf,
        "Figure 1 shows a red arrow connecting a blue input box to a green output box. "
        "Figure 2 is a bar chart whose values must be transcribed, not merely described.",
        x=MARGIN,
        y=705,
        width=PAGE_WIDTH - 2 * MARGIN,
    )
    pdf.drawImage(
        str(assets / "diagram.png"),
        MARGIN,
        410,
        width=PAGE_WIDTH - 2 * MARGIN,
        height=200,
        preserveAspectRatio=True,
        anchor="c",
    )
    pdf.setFont("Helvetica-Oblique", 10)
    pdf.drawString(
        MARGIN, 398, "Figure 1. Data moves from BLUE INPUT to GREEN OUTPUT."
    )
    pdf.drawImage(
        str(assets / "chart.png"),
        MARGIN,
        105,
        width=PAGE_WIDTH - 2 * MARGIN,
        height=250,
        preserveAspectRatio=True,
        anchor="c",
    )
    pdf.drawString(
        MARGIN, 92, "Figure 2. Annual output: 2024=25, 2025=40, 2026=55."
    )
    pdf.showPage()

    pdf.setFont("Helvetica-Bold", 20)
    pdf.drawString(MARGIN, 735, "Two-column order, list, matrix, and merged table")
    column_width = (PAGE_WIDTH - 2 * MARGIN - 28) / 2
    left_x = MARGIN
    right_x = MARGIN + column_width + 28
    left_y = _draw_wrapped(
        pdf,
        "Left column comes first. It contains a numbered list and a matrix reference.",
        x=left_x,
        y=695,
        width=column_width,
    )
    pdf.setFont("Helvetica", 11)
    for item in (
        "1. Preserve paragraph order.",
        "2. Keep inline symbols x_1 and x_2.",
        "3. Do not duplicate this list.",
    ):
        pdf.drawString(left_x + 8, left_y - 8, item)
        left_y -= 19
    _draw_matrix_formula(
        pdf,
        x=left_x + 8,
        y=left_y - 12,
        math_font=math_font,
    )
    _draw_wrapped(
        pdf,
        "Right column follows the complete left column. A conversion that alternates "
        "between columns has the wrong reading order.",
        x=right_x,
        y=695,
        width=column_width,
    )
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(right_x, 585, "Complex table")
    _draw_table(
        pdf,
        [["Region", "Q1", "Q2"], ["North", "10", "12"], ["South", "8", "11"]],
        x=right_x,
        y=560,
        widths=[100, 70, 70],
        row_height=26,
    )
    pdf.setFont("Helvetica", 9)
    pdf.drawString(MARGIN, 55, "Footnote: Q is a ninety-degree rotation matrix.")
    pdf.save()


def _render_pdf(path: Path, output_dir: Path, *, scale: float = 2.0) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    document = pdfium.PdfDocument(str(path))
    rendered: list[Path] = []
    for index in range(len(document)):
        image = document[index].render(scale=scale).to_pil().convert("RGB")
        output = output_dir / f"page-{index + 1:04d}.png"
        image.save(output)
        rendered.append(output)
    document.close()
    return rendered


def _images_to_pdf(images: list[Path], path: Path) -> None:
    pdf = canvas.Canvas(
        str(path), pagesize=letter, pageCompression=1, invariant=1
    )
    for image in images:
        pdf.drawImage(
            str(image),
            0,
            0,
            width=PAGE_WIDTH,
            height=PAGE_HEIGHT,
            preserveAspectRatio=False,
        )
        pdf.showPage()
    pdf.save()


def _degrade_images(images: list[Path], output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    random.seed(20260728)
    outputs: list[Path] = []
    for index, source in enumerate(images, 1):
        image = Image.open(source).convert("RGB")
        image = image.rotate(
            1.2 if index % 2 else -0.9,
            resample=Image.Resampling.BICUBIC,
            expand=False,
            fillcolor="white",
        )
        image = ImageEnhance.Contrast(image).enhance(0.82)
        image = image.filter(ImageFilter.GaussianBlur(radius=0.55))
        pixels = image.load()
        for _ in range(int(image.width * image.height * 0.002)):
            x = random.randrange(image.width)
            y = random.randrange(image.height)
            shade = random.randrange(205, 246)
            pixels[x, y] = (shade, shade, shade)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=58, optimize=True)
        output = output_dir / f"page-{index:04d}.jpg"
        output.write_bytes(buffer.getvalue())
        outputs.append(output)
    return outputs


def _gold_pages() -> list[dict[str, Any]]:
    return [
        {
            "page": 1,
            "blocks": [
                {
                    "id": "g-p1-b1",
                    "type": "heading",
                    "reading_order": 0,
                    "text": "Mixed Content Benchmark",
                },
                {
                    "id": "g-p1-b2",
                    "type": "paragraph",
                    "reading_order": 1,
                    "text": "English text with 中文混排 and deterministic ground truth",
                },
                {
                    "id": "g-p1-b3",
                    "type": "paragraph",
                    "reading_order": 2,
                    "text": (
                        "This born-digital page contains exact text, an inline formula "
                        "E = mc², a display equation, and a structured table. "
                        "The reading order is top to bottom."
                    ),
                    "inline_formulas": ["E=mc^2"],
                },
                {
                    "id": "g-p1-b4",
                    "type": "formula",
                    "reading_order": 3,
                    "latex": "\\int_0^1 x^2\\,dx=\\frac{1}{3}",
                },
                {
                    "id": "g-p1-b5",
                    "type": "table",
                    "reading_order": 4,
                    "table": {
                        "cells": [
                            ["Model", "Text score", "Formula score"],
                            ["A", "98", "91"],
                            ["B", "96", "95"],
                        ],
                        "tsv": (
                            "Model\tText score\tFormula score\n"
                            "A\t98\t91\nB\t96\t95"
                        ),
                    },
                },
            ],
        },
        {
            "page": 2,
            "blocks": [
                {
                    "id": "g-p2-b1",
                    "type": "heading",
                    "reading_order": 5,
                    "text": "Figures, chart data, and cross references",
                },
                {
                    "id": "g-p2-b2",
                    "type": "paragraph",
                    "reading_order": 6,
                    "text": (
                        "Figure 1 shows a red arrow connecting a blue input box to a "
                        "green output box. Figure 2 is a bar chart whose values must "
                        "be transcribed, not merely described."
                    ),
                },
                {
                    "id": "g-p2-b3",
                    "type": "image",
                    "reading_order": 7,
                    "description": (
                        "A red arrow points from the BLUE INPUT box to the GREEN OUTPUT box."
                    ),
                    "image": {
                        "required_facts": [
                            "red arrow",
                            "BLUE INPUT",
                            "GREEN OUTPUT",
                        ],
                        "forbidden_facts": ["blue arrow", "points from output to input"],
                    },
                },
                {
                    "id": "g-p2-b4",
                    "type": "image",
                    "reading_order": 8,
                    "description": (
                        "A bar chart shows annual output values 25 in 2024, "
                        "40 in 2025, and 55 in 2026."
                    ),
                    "image": {
                        "required_facts": [
                            "2024",
                            "25",
                            "2025",
                            "40",
                            "2026",
                            "55",
                        ],
                        "forbidden_facts": ["2024=55", "2026=25"],
                    },
                },
            ],
        },
        {
            "page": 3,
            "blocks": [
                {
                    "id": "g-p3-b1",
                    "type": "heading",
                    "reading_order": 9,
                    "text": "Two-column order, list, matrix, and merged table",
                },
                {
                    "id": "g-p3-b2",
                    "type": "paragraph",
                    "reading_order": 10,
                    "text": (
                        "Left column comes first. It contains a numbered list and "
                        "a matrix reference."
                    ),
                },
                {
                    "id": "g-p3-b3",
                    "type": "list",
                    "reading_order": 11,
                    "text": (
                        "Preserve paragraph order.\nKeep inline symbols x_1 and x_2.\n"
                        "Do not duplicate this list."
                    ),
                    "inline_formulas": ["x_1", "x_2"],
                },
                {
                    "id": "g-p3-b4",
                    "type": "formula",
                    "reading_order": 12,
                    "latex": "Q=\\begin{bmatrix}0&-1\\\\1&0\\end{bmatrix}",
                },
                {
                    "id": "g-p3-b5",
                    "type": "paragraph",
                    "reading_order": 13,
                    "text": (
                        "Right column follows the complete left column. A conversion "
                        "that alternates between columns has the wrong reading order."
                    ),
                },
                {
                    "id": "g-p3-b6",
                    "type": "table",
                    "reading_order": 14,
                    "table": {
                        "cells": [
                            ["Region", "Q1", "Q2"],
                            ["North", "10", "12"],
                            ["South", "8", "11"],
                        ],
                        "tsv": "Region\tQ1\tQ2\nNorth\t10\t12\nSouth\t8\t11",
                    },
                },
            ],
        },
    ]


def _write_case(case_dir: Path, *, source: Path, purpose: str, variant: str) -> None:
    case_dir.mkdir(parents=True, exist_ok=True)
    destination = case_dir / "source.pdf"
    if source.resolve() != destination.resolve():
        destination.write_bytes(source.read_bytes())
    digest = _sha256(destination)
    gold = {
        "schema_version": "1.0",
        "source_sha256": digest,
        "transcription": None,
        "pages": _gold_pages(),
    }
    (case_dir / "gold.json").write_text(
        json.dumps(gold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest = f"""schema_version: "1.0"
case_id: {case_dir.name}
source: source.pdf
language: multilingual
variant: {variant}
content:
  formulas: true
  tables: true
  images: true
  multi_column: true
gold:
  annotations: gold.json
  transcription: null
purpose: {purpose}
"""
    (case_dir / "manifest.yaml").write_text(manifest, encoding="utf-8")


def build(project_root: Path) -> list[Path]:
    cases_root = project_root / "benchmarks" / "cases"
    work = project_root / "tmp" / "pdfs" / "synthetic-corpus"
    assets = work / "assets"
    rendered = work / "rendered"
    assets.mkdir(parents=True, exist_ok=True)
    _diagram(assets / "diagram.png")
    _chart(assets / "chart.png")
    _formula(assets / "formula.png")

    born_dir = cases_root / "mixed-content-born-digital"
    born_dir.mkdir(parents=True, exist_ok=True)
    born_pdf = born_dir / "source.pdf"
    _build_born_digital(born_pdf, assets)
    _write_case(
        born_dir,
        source=born_pdf,
        purpose="Exact mixed-content parsing and reading-order benchmark.",
        variant="born-digital",
    )

    page_images = _render_pdf(born_pdf, rendered / "born", scale=2.0)
    scanned_pdf = work / "scanned.pdf"
    _images_to_pdf(page_images, scanned_pdf)
    scanned_dir = cases_root / "mixed-content-scanned"
    _write_case(
        scanned_dir,
        source=scanned_pdf,
        purpose="Image-only scan benchmark using the same semantic gold.",
        variant="scanned-image-only",
    )

    degraded_images = _degrade_images(page_images, rendered / "degraded")
    degraded_pdf = work / "degraded.pdf"
    _images_to_pdf(degraded_images, degraded_pdf)
    degraded_dir = cases_root / "mixed-content-degraded"
    _write_case(
        degraded_dir,
        source=degraded_pdf,
        purpose="Blur, compression, noise, contrast, and skew robustness benchmark.",
        variant="degraded-scan",
    )
    return [
        born_dir / "source.pdf",
        scanned_dir / "source.pdf",
        degraded_dir / "source.pdf",
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    args = parser.parse_args()
    for path in build(args.project_root.resolve()):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
