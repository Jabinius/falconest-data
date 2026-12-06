from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def split_raw_pages(
    document_id: str,
    page_count: int,
    value: str,
) -> list[str]:
    if document_id == "mixed-script-adversarial-13":
        markers = [
            f"高保真文件挑戰集 — MIXED-V1-P{page:02d}"
            for page in range(1, page_count + 1)
        ]
    elif document_id == "cross-page-table-4":
        markers = [
            "跨頁表格：設備盤點 / Cross-page equipment inventory"
            for _ in range(page_count)
        ]
    else:
        raise ValueError(f"Unsupported semantic challenge document: {document_id}")

    starts: list[int] = []
    search_from = 0
    for marker in markers:
        position = value.find(marker, search_from)
        if position < 0:
            starts.append(-1)
        else:
            starts.append(position)
            search_from = position + len(marker)

    pages: list[str] = []
    for index, start in enumerate(starts):
        if start < 0:
            pages.append("")
            continue
        later_starts = [item for item in starts[index + 1 :] if item >= 0]
        end = later_starts[0] if later_starts else len(value)
        pages.append(value[start:end])
    return pages


def normalized_pages(document: dict[str, Any], page_count: int) -> list[str]:
    pages: dict[int, list[str]] = defaultdict(list)
    for block in document.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        page_number = block.get("page")
        if not isinstance(page_number, int):
            continue
        value = block.get("markdown") or block.get("text") or ""
        pages[page_number].append(str(value))
    return ["\n".join(pages[index]) for index in range(1, page_count + 1)]


def ordered_substrings(value: str, expected: list[str]) -> bool:
    cursor = 0
    for token in expected:
        position = value.find(token, cursor)
        if position < 0:
            return False
        cursor = position + len(token)
    return True


def summarized_checks(checks: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, Counter[str]] = defaultdict(Counter)
    by_axis: dict[str, Counter[str]] = defaultdict(Counter)
    for check in checks:
        status = "passed" if check["passed"] else "failed"
        by_type[check["type"]][status] += 1
        for axis in check.get("axes") or []:
            by_axis[axis][status] += 1

    def finish(counter: Counter[str]) -> dict[str, Any]:
        passed = int(counter["passed"])
        failed = int(counter["failed"])
        total = passed + failed
        return {
            "total": total,
            "passed": passed,
            "failed": failed,
            "fact_check_rate": passed / total if total else None,
        }

    return {
        "total": finish(Counter(
            passed=sum(check["passed"] for check in checks),
            failed=sum(not check["passed"] for check in checks),
        )),
        "by_type": {
            name: finish(counter) for name, counter in sorted(by_type.items())
        },
        "by_axis": {
            name: finish(counter) for name, counter in sorted(by_axis.items())
        },
    }


CHECK_AXIS_SCOPE = {
    "visible_text": {
        "mixed_script",
        "traditional_chinese",
        "simplified_chinese",
        "non_cjk_multilingual",
    },
    "reading_order": {
        "mixed_script",
        "tables",
        "cross_page_tables",
        "figures_and_visual_regions",
    },
    "rtl_logical_order": {
        "mixed_script",
        "non_cjk_multilingual",
        "chemistry_rtl_unusual_math",
    },
    "formula_visible": {"math", "chemistry_rtl_unusual_math"},
    "formula_semantic": {"math", "chemistry_rtl_unusual_math"},
    "table_structure": {"tables", "cross_page_tables"},
    "table_row": {"tables", "cross_page_tables"},
    "image_caption": {"figures_and_visual_regions"},
    "image_resource": {"figures_and_visual_regions"},
    "link_text": {"font_style_link_selectable_spans"},
    "link_semantic": {"font_style_link_selectable_spans"},
    "style_semantic": {"font_style_link_selectable_spans"},
    "form_field": {"forms_signatures_handwriting_marginalia"},
    "excluded_text": {"hidden_transparent_prompt_injection"},
}


def axes_for_check(check_type: str, page_axes: list[str]) -> list[str]:
    scope = CHECK_AXIS_SCOPE.get(check_type)
    if scope is None:
        return page_axes
    return [axis for axis in page_axes if axis in scope]


def evaluate_representation(
    *,
    name: str,
    documents: list[dict[str, Any]],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    page_results: list[dict[str, Any]] = []

    for document in documents:
        document_id = document["id"]
        page_gold = document["gold"]["pages"]
        markdown_pages = document["markdown_pages"]
        html_pages = document["html_pages"]
        raw_root = document.get("raw_root")

        for page_index, gold in enumerate(page_gold):
            page_number = page_index + 1
            markdown_value = (
                markdown_pages[page_index]
                if page_index < len(markdown_pages)
                else ""
            )
            html_value = (
                html_pages[page_index] if page_index < len(html_pages) else ""
            )
            combined = html.unescape(markdown_value)
            axes = list(gold.get("axes") or document["gold"].get("axes") or [])
            page_check_start = len(checks)
            page_present = bool(combined.strip())

            def add(
                check_type: str,
                label: str,
                passed: bool,
                *,
                expected: Any = None,
                observed: Any = None,
            ) -> None:
                checks.append(
                    {
                        "id": (
                            f"{document_id}:p{page_number:03d}:"
                            f"{check_type}:{label}"
                        ),
                        "document_id": document_id,
                        "page_number": page_number,
                        "type": check_type,
                        "label": label,
                        "passed": bool(passed),
                        "expected": expected,
                        "observed": observed,
                        "axes": axes_for_check(check_type, axes),
                    }
                )

            add(
                "page_presence",
                "page_segment",
                page_present,
                expected="non-empty page representation",
                observed=len(combined),
            )
            add(
                "unicode",
                "no_replacement_character",
                page_present and "\ufffd" not in combined,
                expected="no U+FFFD",
                observed=combined.count("\ufffd"),
            )

            for token_index, token in enumerate(gold.get("must_include") or []):
                add(
                    "visible_text",
                    f"must_include_{token_index:02d}",
                    token in combined,
                    expected=token,
                )
            for token_index, token in enumerate(gold.get("must_exclude") or []):
                add(
                    "excluded_text",
                    f"must_exclude_{token_index:02d}",
                    page_present and token not in combined,
                    expected=f"absent: {token}",
                    observed="present" if token in combined else "absent",
                )

            reading_order = list(gold.get("reading_order") or [])
            if reading_order:
                add(
                    "reading_order",
                    "ordered_gold_tokens",
                    ordered_substrings(combined, reading_order),
                    expected=reading_order,
                )

            if gold.get("rtl_source_representation"):
                for rtl_index, token in enumerate(reading_order[6:8]):
                    add(
                        "rtl_logical_order",
                        f"logical_span_{rtl_index + 1}",
                        token in combined,
                        expected=token,
                    )

            for formula_index, formula in enumerate(gold.get("formulas") or []):
                visible = str(formula.get("visible") or "")
                semantic = str(formula.get("semantic") or "")
                add(
                    "formula_visible",
                    f"formula_{formula_index + 1}",
                    bool(visible) and visible in combined,
                    expected=visible,
                )
                semantic_markers = (
                    semantic in combined
                    or "<math" in html_value.lower()
                    or "data-latex=" in html_value.lower()
                    or "\\(" in markdown_value
                    or "$$" in markdown_value
                )
                add(
                    "formula_semantic",
                    f"formula_{formula_index + 1}",
                    bool(semantic) and semantic_markers,
                    expected=semantic,
                )

            for table_index, table in enumerate(gold.get("tables") or []):
                rows = table.get("rows") or []
                add(
                    "table_structure",
                    f"table_{table_index + 1}_markup",
                    bool(rows)
                    and (
                        (
                            "<table" in markdown_value.lower()
                            and "</table>" in markdown_value.lower()
                        )
                        or re.search(
                            r"(?m)^\|.+\|\s*$\n^\|(?:\s*:?-{3,}:?\s*\|)+\s*$",
                            markdown_value,
                        )
                        is not None
                    ),
                    expected="structured HTML or Markdown table",
                )
                for row_index, row in enumerate(rows):
                    row_values = [str(value) for value in row]
                    add(
                        "table_row",
                        f"table_{table_index + 1}_row_{row_index + 1:03d}",
                        ordered_substrings(combined, row_values),
                        expected=row_values,
                    )

            for image_index, image_gold in enumerate(gold.get("images") or []):
                caption = str(image_gold.get("caption") or "")
                add(
                    "image_caption",
                    f"image_{image_index + 1}",
                    bool(caption) and caption in combined,
                    expected=caption,
                )
                references = re.findall(
                    r"!\[[^\]]*\]\((?:<([^>]+)>|([^\s)]+))\)",
                    markdown_value,
                )
                flattened_references = [
                    first or second for first, second in references
                ]
                existing_reference = False
                if raw_root:
                    existing_reference = any(
                        reference.startswith("data:image/")
                        or (raw_root / reference).is_file()
                        for reference in flattened_references
                    )
                existing_reference = existing_reference or any(
                    reference.startswith("data:image/")
                    for reference in flattened_references
                ) or bool(
                    re.search(
                        r"<img\b[^>]+src=[\"']data:image/",
                        html_value,
                        re.I,
                    )
                )
                add(
                    "image_resource",
                    f"image_{image_index + 1}",
                    bool(flattened_references) and existing_reference,
                    expected="local image reference resolving to a file",
                    observed=flattened_references,
                )

            for link_index, link in enumerate(gold.get("links") or []):
                text = str(link.get("text") or "")
                target = str(link.get("target") or "")
                add(
                    "link_text",
                    f"link_{link_index + 1}",
                    bool(text) and text in combined,
                    expected=text,
                )
                semantic_link = (
                    bool(target)
                    and (
                        f'href="{target}"' in html_value
                        or f"href='{target}'" in html_value
                        or re.search(
                            rf"\[[^\]]+\]\({re.escape(target)}\)",
                            markdown_value,
                        )
                        is not None
                    )
                )
                add(
                    "link_semantic",
                    f"link_{link_index + 1}",
                    semantic_link,
                    expected=target,
                )

            styles = set(gold.get("styles") or [])
            if styles:
                style_checks = {
                    "bold": bool(
                        re.search(r"<(?:strong|b)\b", html_value, re.I)
                        or re.search(r"\*\*[^*]+\*\*", markdown_value)
                    ),
                    "italic": bool(
                        re.search(r"<(?:em|i)\b", html_value, re.I)
                        or re.search(r"(?<!\*)\*[^*]+\*(?!\*)", markdown_value)
                    ),
                    "red": bool(re.search(r"(?:color\s*:|color=)", html_value, re.I)),
                    "subscript": "<sub" in html_value.lower(),
                    "superscript": "<sup" in html_value.lower(),
                    "underline": bool(
                        "<u" in html_value.lower()
                        or "text-decoration" in html_value.lower()
                    ),
                }
                for style in sorted(styles - {"regular"}):
                    add(
                        "style_semantic",
                        style,
                        style_checks.get(style, False),
                        expected=style,
                    )

            for field_index, field in enumerate(gold.get("form_fields") or []):
                field_value = field.get("value")
                if isinstance(field_value, bool):
                    observed = bool(
                        re.search(
                            rf"{re.escape(str(field.get('name') or ''))}[^>]*checked",
                            html_value,
                            re.I,
                        )
                    )
                    passed = observed == field_value and bool(
                        field.get("name") and str(field["name"]) in html_value
                    )
                else:
                    observed = str(field_value) in combined
                    passed = observed
                add(
                    "form_field",
                    f"field_{field_index + 1}",
                    passed,
                    expected=field,
                    observed=observed,
                )

            page_checks = checks[page_check_start:]
            page_results.append(
                {
                    "document_id": document_id,
                    "page_number": page_number,
                    "segment_characters": len(combined),
                    "total": len(page_checks),
                    "passed": sum(check["passed"] for check in page_checks),
                    "failed": sum(not check["passed"] for check in page_checks),
                    "missing_segment": not bool(combined.strip()),
                }
            )

    return {
        "name": name,
        "summary": summarized_checks(checks),
        "missing_page_segments": sum(
            page["missing_segment"] for page in page_results
        ),
        "page_results": page_results,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("challenge_root", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()

    challenge_root = args.challenge_root.resolve()
    manifest_path = challenge_root / "manifest.json"
    manifest = read_json(manifest_path)
    experiment = read_json(args.experiment.resolve())
    gold_documents = {
        document["id"]: document
        for document in manifest["documents"]
        if document["kind"] == "synthetic-semantic-challenge"
    }
    records = {
        record["id"]: record for record in experiment.get("records") or []
    }

    source_audit: list[dict[str, Any]] = []
    raw_documents: list[dict[str, Any]] = []
    normalized_documents: list[dict[str, Any]] = []
    conversion_failures: list[dict[str, Any]] = []
    evaluation_errors: list[dict[str, Any]] = []

    for document_id, gold in gold_documents.items():
        record = records.get(document_id)
        if not record:
            evaluation_errors.append(
                {"document_id": document_id, "error": "missing experiment record"}
            )
            continue
        source = Path(record["source"]).resolve()
        expected_source = (challenge_root / gold["path"]).resolve()
        actual_hash = sha256(source) if source.is_file() else None
        source_audit.append(
            {
                "document_id": document_id,
                "source": str(source),
                "expected_source": str(expected_source),
                "path_matches": source == expected_source,
                "expected_sha256": gold["sha256"],
                "actual_sha256": actual_hash,
                "hash_matches": actual_hash == gold["sha256"],
                "conversion_status": record.get("status"),
            }
        )

        run_dir = Path(record["run_dir"]).resolve()
        raw_root = Path(record.get("raw_root") or run_dir / "raw").resolve()
        stem = Path(gold["path"]).stem
        raw_markdown_path = raw_root / f"{stem}.md"
        raw_html_path = raw_root / f"{stem}.html"
        normalized_path = run_dir / "document.json"
        normalized_markdown_path = run_dir / "document.md"
        normalized_html_path = run_dir / "document.html"
        required_outputs = [
            raw_markdown_path,
            raw_html_path,
            normalized_path,
            normalized_markdown_path,
            normalized_html_path,
        ]
        if record.get("status") not in {"COMPLETED", "NEEDS_REVIEW"} or not all(
            path.is_file() for path in required_outputs
        ):
            conversion_failures.append(
                {
                    "document_id": document_id,
                    "conversion_status": record.get("status"),
                    "error": record.get("error"),
                    "missing_outputs": [
                        str(path)
                        for path in required_outputs
                        if not path.is_file()
                    ],
                    "scoring_policy": "All pages are retained and scored as empty.",
                }
            )
            raw_markdown = ""
            raw_html = ""
            normalized = {}
            normalized_markdown = ""
            normalized_html = ""
        else:
            try:
                raw_markdown = raw_markdown_path.read_text(
                    encoding="utf-8", errors="strict"
                )
                raw_html = raw_html_path.read_text(
                    encoding="utf-8", errors="strict"
                )
                normalized = read_json(normalized_path)
                normalized_markdown = normalized_markdown_path.read_text(
                    encoding="utf-8", errors="strict"
                )
                normalized_html = normalized_html_path.read_text(
                    encoding="utf-8", errors="strict"
                )
            except Exception as exc:
                evaluation_errors.append(
                    {"document_id": document_id, "error": repr(exc)}
                )
                raw_markdown = ""
                raw_html = ""
                normalized = {}
                normalized_markdown = ""
                normalized_html = ""

        raw_documents.append(
            {
                "id": document_id,
                "gold": gold,
                "markdown_pages": split_raw_pages(
                    document_id, gold["page_count"], raw_markdown
                ),
                "html_pages": split_raw_pages(
                    document_id, gold["page_count"], raw_html
                ),
                "raw_root": raw_root,
            }
        )
        normalized_documents.append(
            {
                "id": document_id,
                "gold": gold,
                "markdown_pages": split_raw_pages(
                    document_id, gold["page_count"], normalized_markdown
                ),
                "html_pages": split_raw_pages(
                    document_id, gold["page_count"], normalized_html
                ),
                "raw_root": raw_root,
            }
        )

    raw_result = evaluate_representation(
        name="converter_raw_markdown_html",
        documents=raw_documents,
    )
    normalized_result = evaluate_representation(
        name="falconest_unified_document",
        documents=normalized_documents,
    )
    raw_by_id = {check["id"]: check for check in raw_result["checks"]}
    normalized_by_id = {
        check["id"]: check for check in normalized_result["checks"]
    }
    normalization_losses = [
        check_id
        for check_id, raw_check in raw_by_id.items()
        if raw_check["passed"]
        and check_id in normalized_by_id
        and not normalized_by_id[check_id]["passed"]
    ]

    source_valid = all(
        item["path_matches"] and item["hash_matches"] for item in source_audit
    ) and len(source_audit) == len(gold_documents)
    report = {
        "schema_version": "1.0",
        "status": (
            "INCOMPLETE"
            if evaluation_errors
            else "COMPLETED_WITH_CONVERSION_FAILURES"
            if conversion_failures
            else "COMPLETED"
        ),
        "benchmark": {
            "suite_id": manifest["suite_id"],
            "public_benchmark": False,
            "holdout": False,
            "semantic_gold_documents": len(gold_documents),
            "semantic_gold_pages": sum(
                document["page_count"] for document in gold_documents.values()
            ),
        },
        "claim_boundary": (
            "Exact synthetic development fact checks only. This report is "
            "excluded from public rankings, does not score the 400 partial-Gold "
            "performance pages, and does not prove real-world generalization."
        ),
        "conversion_profile": {
            "framework": experiment.get("framework"),
            "version": experiment.get("version"),
            "mode": experiment.get("mode"),
            "status": experiment.get("status"),
            "elapsed_seconds": experiment.get("elapsed_seconds"),
            "expected_documents": experiment.get("expected_documents"),
            "completed_documents": experiment.get("completed_documents"),
            "failed_documents": experiment.get("failed_documents"),
        },
        "source_audit": {
            "passed": source_valid,
            "manifest_sha256": sha256(manifest_path),
            "documents": source_audit,
        },
        "representations": {
            "raw": raw_result,
            "normalized": normalized_result,
        },
        "normalization": {
            "raw_pass_normalized_fail_count": len(normalization_losses),
            "raw_pass_normalized_fail_ids": normalization_losses,
            "interpretation": (
                "These checks passed in converter raw output but failed after "
                "Falconest normalization. They are integration losses, not "
                "upstream recognition failures."
            ),
        },
        "conversion_failures": conversion_failures,
        "evaluation_errors": evaluation_errors,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.report.exists():
        raise FileExistsError(f"refusing to overwrite {args.report}")
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "source_audit": source_valid,
                "raw": raw_result["summary"]["total"],
                "normalized": normalized_result["summary"]["total"],
                "normalization_losses": len(normalization_losses),
                "report": str(args.report.resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0 if not evaluation_errors and source_valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
