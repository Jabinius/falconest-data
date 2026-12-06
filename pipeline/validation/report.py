from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import textwrap
from collections import Counter
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

from pipeline.util import PROJECT_ROOT, read_json, write_json
from pipeline.protocol import (
    ProtocolValidationError,
    validate_document,
    validate_html,
)
from pipeline.validation.semantic_probes import probe_pdf_semantic_risks
from pipeline.normalize.native_text_coverage import mojibake_marker_count


INLINE_MATH = re.compile(r"(?<!\\)\$(?!\$)(.+?)(?<!\\)\$")
BLOCK_MATH = re.compile(r"(?ms)^\s*\$\$\s*(.*?)\s*\$\$\s*$")
SLASH_INLINE_MATH = re.compile(r"(?s)\\\((.*?)\\\)")
SLASH_BLOCK_MATH = re.compile(r"(?s)\\\[(.*?)\\\]")
WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|[\u3400-\u9fff]")


def extract_formulas(markdown: str) -> list[dict[str, Any]]:
    formulas: list[dict[str, Any]] = []
    masked = list(markdown)
    for pattern in (BLOCK_MATH, SLASH_BLOCK_MATH):
        for match in pattern.finditer(markdown):
            formulas.append(
                {
                    "id": f"f{len(formulas) + 1}",
                    "latex": match.group(1).strip(),
                    "display": True,
                    "line": markdown.count("\n", 0, match.start()) + 1,
                }
            )
            for index in range(match.start(), match.end()):
                if masked[index] != "\n":
                    masked[index] = " "
    masked_text = "".join(masked)
    for pattern in (INLINE_MATH, SLASH_INLINE_MATH):
        for match in pattern.finditer(masked_text):
            formulas.append(
                {
                    "id": f"f{len(formulas) + 1}",
                    "latex": match.group(1).strip(),
                    "display": False,
                    "line": markdown.count("\n", 0, match.start()) + 1,
                }
            )
    return formulas


def _balanced(value: str, opening: str, closing: str) -> bool:
    depth = 0
    escaped = False
    for char in value:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def formula_errors(latex: str) -> list[str]:
    errors = []
    for opening, closing, name in (
        ("{", "}", "braces"),
        ("[", "]", "brackets"),
        ("(", ")", "parentheses"),
    ):
        if not _balanced(latex, opening, closing):
            errors.append(f"unbalanced_{name}")
    if Counter(re.findall(r"\\begin\s*\{([^}]+)\}", latex)) != Counter(
        re.findall(r"\\end\s*\{([^}]+)\}", latex)
    ):
        errors.append("environment_mismatch")
    if "\ufffd" in latex:
        errors.append("replacement_character")
    return errors


def _katex_validate(formulas: list[dict[str, Any]], validation_dir: Path) -> dict[str, Any]:
    script = PROJECT_ROOT / "pipeline" / "validation" / "katex_validate.mjs"
    module_dir = PROJECT_ROOT / "pipeline" / "export" / "vendor" / "katex"
    if not script.is_file() or not (module_dir / "katex.min.js").is_file():
        return {"available": False, "failures": [], "pass_rate": None}
    input_path = validation_dir / "formulas.json"
    output_path = validation_dir / "katex.json"
    write_json(input_path, formulas)
    result = subprocess.run(
        ["node", str(script), str(input_path), str(output_path), str(module_dir / "katex.min.js")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode or not output_path.is_file():
        return {
            "available": False,
            "error": (result.stderr or result.stdout)[-2000:],
            "failures": [],
            "pass_rate": None,
        }
    values = read_json(output_path)
    failures = [item for item in values if not item["ok"]]
    return {
        "available": True,
        "failures": failures,
        "pass_rate": (
            (len(values) - len(failures)) / len(values) if values else None
        ),
    }


def _checks(document: dict[str, Any], run_dir: Path, source: Path) -> list[dict[str, str]]:
    checks = []

    def add(status: str, name: str, detail: str) -> None:
        checks.append({"status": status, "name": name, "detail": detail})

    for name in (
        "run.json",
        "document.json",
        "document.md",
        "document.txt",
        "document.html",
        "raw",
        "assets",
    ):
        path = run_dir / name
        add("PASS" if path.exists() else "FAIL", f"artifact:{name}", str(path))
    blocks = document.get("blocks", [])
    expected = document.get("source", {}).get("page_count")
    pages = {int(block.get("page", 0)) for block in blocks if isinstance(block, dict)}
    usable_blocks = sum(
        bool(
            block.get("text")
            or block.get("latex")
            or block.get("table")
            or block.get("image")
        )
        for block in blocks
        if isinstance(block, dict)
    )
    add(
        "PASS" if blocks and usable_blocks else "FAIL",
        "content_coverage",
        f"blocks={len(blocks)}, usable_blocks={usable_blocks}",
    )
    add(
        (
            "PASS"
            if isinstance(expected, int) and len(pages) == expected
            else "WARN"
        ),
        "represented_pages",
        f"expected_pages={expected}, represented_pages={len(pages)}",
    )
    invalid_pages = sum(
        not isinstance(block.get("page"), int)
        or block.get("page", 0) < 1
        or (isinstance(expected, int) and block.get("page", 0) > expected)
        for block in blocks
        if isinstance(block, dict)
    )
    add(
        "PASS" if not invalid_pages else "FAIL",
        "page_bounds",
        f"expected_pages={expected}, represented_pages={len(pages)}, invalid={invalid_pages}",
    )
    bad_boxes = 0
    missing_resources = []
    for block in blocks:
        bbox = block.get("bbox")
        if bbox is not None and (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(isinstance(item, (int, float)) for item in bbox)
            or bbox[0] > bbox[2]
            or bbox[1] > bbox[3]
        ):
            bad_boxes += 1
        provenance = block.get("provenance")
        crop = (
            provenance.get("source_asset")
            if isinstance(provenance, dict)
            else None
        )
        if crop and not (run_dir / "raw" / str(crop)).is_file():
            missing_resources.append(str(crop))
    add("PASS" if not bad_boxes else "FAIL", "bbox_integrity", f"invalid={bad_boxes}")
    add(
        "PASS" if not missing_resources else "WARN",
        "resource_integrity",
        f"missing={len(missing_resources)}",
    )
    html_path = run_dir / "document.html"
    broken_html_links = []
    if html_path.is_file():
        html_value = html_path.read_text(encoding="utf-8", errors="replace")
        for target in re.findall(r"(?:src|href)=[\"']([^\"']+)[\"']", html_value, re.I):
            if target.startswith(("http://", "https://", "data:", "#")):
                continue
            clean_target = target.split("#", 1)[0].split("?", 1)[0]
            if clean_target and not (run_dir / clean_target).is_file():
                broken_html_links.append(target)
    add(
        "PASS" if not broken_html_links else "FAIL",
        "html_resource_links",
        f"missing={len(broken_html_links)}",
    )
    try:
        validate_document(document)
        if html_path.is_file():
            validate_html(
                document,
                html_path.read_text(encoding="utf-8", errors="replace"),
            )
        add("PASS", "output_protocol_3_0_1", "document and HTML are valid")
    except ProtocolValidationError as exc:
        add("FAIL", "output_protocol_3_0_1", str(exc))
    return checks


def _evidence_pages(document: dict[str, Any], maximum: int = 5) -> list[int]:
    page_count = int(document.get("source", {}).get("page_count") or 1)
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    candidates = [1]
    for block_type in ("formula", "table", "image"):
        page = next(
            (
                int(item["page"])
                for item in blocks
                if item.get("type") == block_type
                and isinstance(item.get("page"), int)
            ),
            None,
        )
        if page is not None:
            candidates.append(page)
    candidates.extend([max(1, (page_count + 1) // 2), page_count])
    result: list[int] = []
    for page in candidates:
        if 1 <= page <= page_count and page not in result:
            result.append(page)
        if len(result) >= maximum:
            break
    return result


def _render_evidence(
    run_dir: Path, source: Path, document: dict[str, Any]
) -> list[str]:
    """Render representative source pages beside page-specific narration."""
    evidence_dir = run_dir / "validation" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[str] = []
    try:
        pdf = pdfium.PdfDocument(str(source))
        if len(pdf) == 0:
            pdf.close()
            return []
        for page_number in _evidence_pages(document):
            if page_number > len(pdf):
                continue
            output = evidence_dir / f"page-{page_number:04d}-comparison.png"
            rendered = (
                pdf[page_number - 1].render(scale=1.35).to_pil().convert("RGB")
            )
            panel_width = min(max(rendered.width, 900), 1400)
            panel_height = rendered.height
            preview = Image.new("RGB", (panel_width, panel_height), "white")
            draw = ImageDraw.Draw(preview)
            font = ImageFont.load_default()
            draw.rectangle(
                (0, 0, panel_width - 1, panel_height - 1), outline="#d0d7de"
            )
            draw.text(
                (24, 20),
                f"Page {page_number}: normalized facts and narration",
                fill="#111111",
                font=font,
            )
            page_blocks = [
                item
                for item in document.get("blocks", [])
                if isinstance(item, dict) and item.get("page") == page_number
            ]
            parts = []
            for block in page_blocks:
                narration = block.get("natural_language")
                text = (
                    narration.get("text")
                    if isinstance(narration, dict)
                    else block.get("text")
                    or block.get("latex")
                )
                parts.append(f"[{block.get('type')}] {text or ''}")
            plain = re.sub(r"\s+", " ", " ".join(parts)).strip()
            y = 48
            for line in textwrap.wrap(plain[:7000], width=105):
                if y + 16 >= panel_height:
                    draw.text((24, y), "...", fill="#555555", font=font)
                    break
                draw.text((24, y), line, fill="#222222", font=font)
                y += 16
            canvas = Image.new(
                "RGB",
                (rendered.width + panel_width + 24, panel_height),
                "#f3f4f6",
            )
            canvas.paste(rendered, (0, 0))
            canvas.paste(preview, (rendered.width + 24, 0))
            canvas.save(output, optimize=True)
            outputs.append(
                str(output.relative_to(run_dir / "validation")).replace("\\", "/")
            )
        pdf.close()
        return outputs
    except Exception:
        return []


def validate_run(run_dir: Path, source: Path) -> dict[str, Any]:
    document = read_json(run_dir / "document.json")
    markdown = (run_dir / "document.md").read_text(encoding="utf-8", errors="replace")
    formulas = extract_formulas(markdown)
    for formula in formulas:
        formula["structural_errors"] = formula_errors(formula["latex"])
    validation_dir = run_dir / "validation"
    validation_dir.mkdir(parents=True, exist_ok=True)
    katex = _katex_validate(formulas, validation_dir)
    prose = BLOCK_MATH.sub(" ", markdown)
    prose = SLASH_BLOCK_MATH.sub(" ", prose)
    prose = INLINE_MATH.sub(" ", prose)
    prose = SLASH_INLINE_MATH.sub(" ", prose)
    prose = re.sub(r"!\[[^\]]*]\([^)]*\)", " ", prose)
    words = WORD_RE.findall(prose)
    sentences = [
        item.strip()
        for item in re.split(r"(?<=[.!?。！？])\s*", re.sub(r"\s+", " ", prose))
        if item.strip()
    ]
    repeated_words = re.findall(r"\b([A-Za-z]{2,})\s+\1\b", prose, re.I)
    short_sentences = [item for item in sentences if len(WORD_RE.findall(item)) < 4]
    long_sentences = [item for item in sentences if len(WORD_RE.findall(item)) > 70]
    structural_failures = [item for item in formulas if item["structural_errors"]]
    blocks = [
        item for item in document.get("blocks", []) if isinstance(item, dict)
    ]
    block_type_counts = Counter(str(item.get("type") or "unknown") for item in blocks)
    formula_blocks = [item for item in blocks if item.get("type") == "formula"]
    repaired_formula_blocks = [
        item for item in formula_blocks if bool(item.get("formula_repairs"))
    ]
    inline_formulas = []
    for block in blocks:
        if block.get("type") == "formula":
            continue
        inline_formulas.extend(
            item
            for item in extract_formulas(str(block.get("markdown") or ""))
            if not item["display"]
        )
    image_blocks = [item for item in blocks if item.get("type") == "image"]
    described_images = [
        item for item in image_blocks if bool(str(item.get("description") or "").strip())
    ]
    table_blocks = [item for item in blocks if item.get("type") == "table"]
    structured_tables = [
        item
        for item in table_blocks
        if isinstance(item.get("table"), dict)
        and bool(item["table"].get("cells"))
    ]
    natural_blocks = [
        item
        for item in blocks
        if isinstance(item.get("natural_language"), dict)
        and bool(str(item["natural_language"].get("text") or "").strip())
    ]
    review_blocks = [
        item
        for item in natural_blocks
        if bool(item["natural_language"].get("requires_review"))
    ]
    confident_blocks = [
        item for item in blocks if isinstance(item.get("confidence"), (int, float))
    ]
    bbox_blocks = [item for item in blocks if item.get("bbox") is not None]
    semantic_probe = probe_pdf_semantic_risks(source, document)
    evidence = _render_evidence(run_dir, source, document)
    checks = _checks(document, run_dir, source)
    mojibake_markers = mojibake_marker_count(markdown)
    checks.extend(
        [
            {
                "status": (
                    "FAIL"
                    if semantic_probe["critical_count"]
                    else "WARN"
                    if semantic_probe["warning_count"]
                    else "PASS"
                ),
                "name": "gold_free_semantic_risk_probes",
                "detail": (
                    f"critical={semantic_probe['critical_count']}, "
                    f"warnings={semantic_probe['warning_count']}, gold_used=false"
                ),
            },
            {
                "status": "PASS" if not structural_failures else "WARN",
                "name": "formula_structure",
                "detail": f"formulas={len(formulas)}, failures={len(structural_failures)}",
            },
            {
                "status": "PASS" if not repaired_formula_blocks else "WARN",
                "name": "formula_repairs",
                "detail": f"repaired={len(repaired_formula_blocks)}",
            },
            {
                "status": "PASS" if "\ufffd" not in markdown else "FAIL",
                "name": "replacement_characters",
                "detail": str(markdown.count("\ufffd")),
            },
            {
                "status": "FAIL" if mojibake_markers else "PASS",
                "name": "mojibake_markers",
                "detail": str(mojibake_markers),
            },
            {
                "status": (
                    "PASS"
                    if not image_blocks or len(described_images) == len(image_blocks)
                    else "WARN"
                ),
                "name": "image_description_coverage",
                "detail": (
                    f"images={len(image_blocks)}, described={len(described_images)}"
                ),
            },
            {
                "status": (
                    "PASS"
                    if not table_blocks or len(structured_tables) == len(table_blocks)
                    else "WARN"
                ),
                "name": "table_structure_coverage",
                "detail": (
                    f"tables={len(table_blocks)}, structured={len(structured_tables)}"
                ),
            },
            {
                "status": "PASS" if len(natural_blocks) == len(blocks) else "WARN",
                "name": "natural_language_coverage",
                "detail": (
                    f"blocks={len(blocks)}, narrated={len(natural_blocks)}, "
                    f"review={len(review_blocks)}"
                ),
            },
            {
                "status": "PASS" if confident_blocks else "WARN",
                "name": "confidence_availability",
                "detail": (
                    f"blocks={len(blocks)}, with_confidence={len(confident_blocks)}"
                ),
            },
        ]
    )
    summary = {
        "pass": sum(item["status"] == "PASS" for item in checks),
        "warn": sum(item["status"] == "WARN" for item in checks),
        "fail": sum(item["status"] == "FAIL" for item in checks),
    }
    report = {
        "schema_version": "3.0.1",
        "run_id": document["run_id"],
        "source": document["source"],
        "recognition": document["recognition"],
        "summary": summary,
        "semantic_risk_probe": semantic_probe,
        "evidence": evidence,
        "checks": checks,
        "metrics": {
            "markdown_characters": len(markdown),
            "word_count": len(words),
            "sentence_count": len(sentences),
            "short_sentence_count": len(short_sentences),
            "long_sentence_count": len(long_sentences),
            "repeated_word_count": len(repeated_words),
            "formula_count": len(formulas),
            "formula_block_count": len(formula_blocks),
            "formula_repair_count": len(repaired_formula_blocks),
            "inline_formula_count": len(inline_formulas),
            "formula_structural_failures": len(structural_failures),
            "katex_available": katex["available"],
            "katex_pass_rate": katex.get("pass_rate"),
            "katex_failures": len(katex.get("failures", [])),
            "block_count": len(blocks),
            "block_type_counts": dict(sorted(block_type_counts.items())),
            "represented_page_count": len(
                {
                    int(item["page"])
                    for item in blocks
                    if isinstance(item.get("page"), int)
                }
            ),
            "bbox_coverage": len(bbox_blocks) / len(blocks) if blocks else 0,
            "confidence_coverage": (
                len(confident_blocks) / len(blocks) if blocks else 0
            ),
            "image_count": len(image_blocks),
            "image_description_coverage": (
                len(described_images) / len(image_blocks) if image_blocks else None
            ),
            "table_count": len(table_blocks),
            "table_structure_coverage": (
                len(structured_tables) / len(table_blocks) if table_blocks else None
            ),
            "natural_language_coverage": (
                len(natural_blocks) / len(blocks) if blocks else 0
            ),
            "natural_language_review_rate": (
                len(review_blocks) / len(natural_blocks) if natural_blocks else 0
            ),
            "semantic_probe_critical_count": semantic_probe["critical_count"],
            "semantic_probe_warning_count": semantic_probe["warning_count"],
        },
        "samples": {
            "structural_formula_failures": structural_failures[:50],
            "katex_failures": katex.get("failures", [])[:50],
            "short_sentences": short_sentences[:20],
            "long_sentences": long_sentences[:20],
            "semantic_probe_critical": semantic_probe["critical"][:50],
            "semantic_probe_warnings": semantic_probe["warnings"][:50],
        },
    }
    write_json(validation_dir / "report.json", report)
    lines = [
        f"# Validation report: {source.name}",
        "",
        f"- Run: `{document['run_id']}`",
        f"- Framework: `{document['recognition']['framework']} {document['recognition']['version']}`",
        f"- Mode: `{document['recognition']['mode']}`",
        f"- Summary: {summary['pass']} PASS, {summary['warn']} WARN, {summary['fail']} FAIL",
        "",
        "## Checks",
        "",
        "| Status | Check | Detail |",
        "|---|---|---|",
    ]
    for item in checks:
        lines.append(
            f"| {item['status']} | {item['name']} | {item['detail'].replace('|', '\\|')} |"
        )
    lines.extend(["", "## Metrics", "", "| Metric | Value |", "|---|---|"])
    for name, value in report["metrics"].items():
        lines.append(f"| {name} | {value} |")
    if evidence:
        lines.extend(["", "## Evidence", ""])
        lines.extend(f"- `{item}`" for item in evidence)
    (validation_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    rows = "".join(
        f"<tr><td>{html.escape(item['status'])}</td><td>{html.escape(item['name'])}</td>"
        f"<td>{html.escape(item['detail'])}</td></tr>"
        for item in checks
    )
    evidence_html = (
        f"<p><img style='max-width:100%' src='{html.escape(evidence[0])}' "
        "alt='source and extraction evidence'></p>"
        if evidence
        else ""
    )
    (validation_dir / "report.html").write_text(
        f"<!doctype html><meta charset='utf-8'><title>Validation</title>"
        f"<h1>{html.escape(source.name)}</h1><p>{summary}</p>"
        f"{evidence_html}"
        f"<table border='1' cellspacing='0' cellpadding='6'><tr><th>Status</th><th>Check</th><th>Detail</th></tr>{rows}</table>",
        encoding="utf-8",
    )

    archive = _archive_validation_outputs(
        validation_dir=validation_dir,
        source=source,
        run_id=str(document["run_id"]),
    )
    report["central_archive"] = archive
    write_json(validation_dir / "report.json", report)
    if archive["status"] == "COMPLETED":
        shutil.copy2(
            validation_dir / "report.json",
            Path(str(archive["path"])) / "report.json",
        )
    return report


def _archive_validation_outputs(
    *, validation_dir: Path, source: Path, run_id: str
) -> dict[str, Any]:
    configured = os.environ.get("FALCONEST_VALIDATION_ARCHIVE_ROOT")
    if configured is not None and configured.strip().casefold() in {
        "",
        "0",
        "false",
        "off",
        "disabled",
        "none",
    }:
        return {
            "status": "DISABLED",
            "path": None,
            "required_for_run": False,
        }
    archive_root = (
        Path(configured).expanduser().resolve()
        if configured is not None
        else PROJECT_ROOT / "benchmarks" / "validation" / "reports"
    )
    safe_pdf_id = re.sub(r"[^A-Za-z0-9._-]+", "-", source.stem).strip("-") or "document"
    safe_run_id = re.sub(r"[^A-Za-z0-9._-]+", "-", run_id).strip("-")
    central_dir = archive_root / safe_run_id / safe_pdf_id
    try:
        central_dir.mkdir(parents=True, exist_ok=True)
        for name in ("report.json", "report.md", "report.html"):
            shutil.copy2(validation_dir / name, central_dir / name)
        if (central_dir / "evidence").exists():
            shutil.rmtree(central_dir / "evidence")
        if (validation_dir / "evidence").exists():
            shutil.copytree(validation_dir / "evidence", central_dir / "evidence")
    except OSError as exc:
        if configured is not None:
            raise
        return {
            "status": "SKIPPED_UNWRITABLE_DEFAULT",
            "path": str(central_dir),
            "required_for_run": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "status": "COMPLETED",
        "path": str(central_dir),
        "required_for_run": False,
    }
