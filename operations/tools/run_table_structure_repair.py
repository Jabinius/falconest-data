from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


TABLE_RE = re.compile(r"<table\b[^>]*>.*?</table>", re.IGNORECASE | re.DOTALL)
ROW_RE = re.compile(
    r"<tr\b[^>]*>(?P<body>.*?)</tr>", re.IGNORECASE | re.DOTALL
)
CELL_RE = re.compile(
    r"<(?P<tag>td|th)(?P<attrs>\s[^>]*)?>(?P<body>.*?)</(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]+>")
NUMERIC_RE = re.compile(r"\d")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _visible_text(value: str) -> str:
    without_tags = TAG_RE.sub(" ", value)
    return " ".join(html.unescape(without_tags).split())


def _cells(row: str) -> list[re.Match[str]]:
    return list(CELL_RE.finditer(row))


def _is_header_candidate(
    cells: list[re.Match[str]],
    next_cells: list[re.Match[str]],
) -> bool:
    if len(cells) < 2 or len(cells) != len(next_cells):
        return False
    if any(match.group("tag").lower() != "td" for match in cells):
        return False
    if any(
        re.search(r"\b(?:rowspan|colspan)\s*=", match.group("attrs") or "", re.I)
        for match in cells
    ):
        return False
    texts = [_visible_text(match.group("body")) for match in cells]
    next_texts = [
        _visible_text(match.group("body")) for match in next_cells
    ]
    if any(not value or len(value) > 50 for value in texts):
        return False
    if any(NUMERIC_RE.search(value) for value in texts):
        return False
    if not any(NUMERIC_RE.search(value) for value in next_texts):
        return False
    return True


def _promote_header_row(row: str) -> str:
    promoted = re.sub(
        r"<td(?P<attrs>\s[^>]*)?>",
        lambda match: (
            '<th scope="col"'
            + (match.group("attrs") or "")
            + ">"
        ),
        row,
        flags=re.IGNORECASE,
    )
    return re.sub(r"</td>", "</th>", promoted, flags=re.IGNORECASE)


def _promote_colgroup_row(row: str) -> str:
    promoted = re.sub(
        r"<td(?P<attrs>\s[^>]*)?>",
        lambda match: (
            '<th scope="colgroup"'
            + (match.group("attrs") or "")
            + ">"
        ),
        row,
        count=1,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"</td>", "</th>", promoted, count=1, flags=re.IGNORECASE
    )


def _colspan(cell: re.Match[str]) -> int:
    match = re.search(
        r"\bcolspan\s*=\s*[\"']?(\d+)",
        cell.group("attrs") or "",
        re.IGNORECASE,
    )
    return int(match.group(1)) if match else 1


def _replace_colspan(row: str, original: int, replacement: int) -> str:
    return re.sub(
        rf"(\bcolspan\s*=\s*[\"']?){original}([\"']?)",
        rf"\g<1>{replacement}\2",
        row,
        count=1,
        flags=re.IGNORECASE,
    )


def _remove_only_empty_cell(
    row: str, expected_columns: int
) -> tuple[str, bool]:
    cells = _cells(row)
    if len(cells) != expected_columns + 1:
        return row, False
    empty = [
        index
        for index, match in enumerate(cells)
        if not _visible_text(match.group("body"))
    ]
    if len(empty) != 1 or empty[0] in {0, len(cells) - 1}:
        return row, False
    target = cells[empty[0]]
    repaired = row[: target.start()] + row[target.end() :]
    before = [
        _visible_text(match.group("body"))
        for match in cells
        if _visible_text(match.group("body"))
    ]
    after = [
        _visible_text(match.group("body"))
        for match in _cells(repaired)
        if _visible_text(match.group("body"))
    ]
    if before != after:
        raise AssertionError("Non-empty table cell text changed during repair")
    return repaired, True


def _remove_leading_subtotal_empty_cell(
    row: str, expected_columns: int
) -> tuple[str, bool]:
    cells = _cells(row)
    if len(cells) != expected_columns + 1:
        return row, False
    texts = [_visible_text(match.group("body")) for match in cells]
    if (
        texts[0]
        or texts[-1]
        or any(not value for value in texts[1:-1])
        or not any(NUMERIC_RE.search(value) for value in texts[1:-1])
    ):
        return row, False
    repaired = row[: cells[0].start()] + row[cells[0].end() :]
    before = [value for value in texts if value]
    after = [
        _visible_text(match.group("body"))
        for match in _cells(repaired)
        if _visible_text(match.group("body"))
    ]
    if before != after:
        raise AssertionError("Subtotal text changed during structural repair")
    return repaired, True


def _repair_table(table: str) -> tuple[str, list[dict[str, Any]]]:
    matches = list(ROW_RE.finditer(table))
    rows = [match.group(0) for match in matches]
    operations: list[dict[str, Any]] = []
    header_indices = {
        index
        for index, row in enumerate(rows)
        if index + 1 < len(rows)
        and _is_header_candidate(_cells(row), _cells(rows[index + 1]))
    }
    header_widths = {len(_cells(rows[index])) for index in header_indices}
    canonical_columns = (
        min(header_widths) if len(header_widths) == 1 else None
    )
    repaired_rows: list[str] = []
    for index, row in enumerate(rows):
        current_cells = _cells(row)
        if canonical_columns is not None and (
            len(current_cells) == 1
            and _colspan(current_cells[0]) == canonical_columns + 1
        ):
            row = _replace_colspan(
                row, canonical_columns + 1, canonical_columns
            )
            operations.append(
                {
                    "operation": "normalize-full-span-to-header-width",
                    "row_index": index,
                    "column_count": canonical_columns,
                    "recognized_text_changed": False,
                }
            )
            if (
                _visible_text(current_cells[0].group("body"))
                and index + 1 in header_indices
            ):
                row = _promote_colgroup_row(row)
                operations.append(
                    {
                        "operation": "promote-structural-colgroup-header",
                        "row_index": index,
                        "column_count": canonical_columns,
                        "recognized_text_changed": False,
                    }
                )
        if index in header_indices:
            row = _promote_header_row(row)
            operations.append(
                {
                    "operation": "promote-structural-column-header",
                    "row_index": index,
                    "column_count": canonical_columns,
                    "recognized_text_changed": False,
                }
            )
        elif canonical_columns is not None:
            row, removed = _remove_only_empty_cell(
                row, canonical_columns
            )
            if removed:
                operations.append(
                    {
                        "operation": "remove-single-interior-empty-cell",
                        "row_index": index,
                        "column_count": canonical_columns,
                        "recognized_text_changed": False,
                    }
                )
            row, subtotal_removed = _remove_leading_subtotal_empty_cell(
                row, canonical_columns
            )
            if subtotal_removed:
                operations.append(
                    {
                        "operation": (
                            "remove-leading-empty-cell-from-subtotal"
                        ),
                        "row_index": index,
                        "column_count": canonical_columns,
                        "recognized_text_changed": False,
                    }
                )
        repaired_rows.append(row)

    repaired = table
    for match, row in reversed(list(zip(matches, repaired_rows))):
        repaired = repaired[: match.start()] + row + repaired[match.end() :]
    if _visible_text(repaired) != _visible_text(table):
        raise AssertionError("Visible table text changed during structural repair")
    return repaired, operations


def repair_markdown(markdown: str) -> tuple[str, list[dict[str, Any]]]:
    repairs: list[dict[str, Any]] = []
    repaired = markdown
    tables = list(TABLE_RE.finditer(markdown))
    for table_index, match in reversed(list(enumerate(tables))):
        candidate, operations = _repair_table(match.group(0))
        if not operations:
            continue
        repaired = repaired[: match.start()] + candidate + repaired[match.end() :]
        repairs.append(
            {
                "table_index": table_index,
                "operations": operations,
            }
        )
    repairs.reverse()
    return repaired, repairs


def run(
    dataset_root: Path,
    source_experiment_path: Path,
    output_root: Path,
) -> dict[str, Any]:
    started = time.perf_counter()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    outputs_root = output_root / "outputs"
    outputs_root.mkdir(parents=True)
    source_experiment = _read_json(source_experiment_path)
    records: list[dict[str, Any]] = []
    for source_record in source_experiment.get("records", []):
        if (
            not isinstance(source_record, dict)
            or source_record.get("status") != "COMPLETED"
        ):
            continue
        source = Path(str(source_record["source"])).resolve()
        source_output = Path(str(source_record["output"])).resolve()
        markdown = source_output.read_text(
            encoding="utf-8", errors="strict"
        )
        repaired, repairs = repair_markdown(markdown)
        relative_pdf = source.relative_to(dataset_root)
        output_path = outputs_root / relative_pdf.with_suffix(".md")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            repaired, encoding="utf-8", errors="strict", newline="\n"
        )
        records.append(
            {
                "id": source_record["id"],
                "category": source_record.get("category"),
                "source": str(source),
                "status": "COMPLETED",
                "output": str(output_path),
                "source_output": str(source_output),
                "source_markdown_sha256": _sha256_text(markdown),
                "output_markdown_sha256": _sha256_text(repaired),
                "repair_count": sum(
                    len(item["operations"]) for item in repairs
                ),
                "repairs": repairs,
            }
        )

    postprocess_elapsed = time.perf_counter() - started
    inference_elapsed = float(
        source_experiment.get("inference_elapsed_seconds")
        or source_experiment.get("elapsed_seconds")
        or 0.0
    )
    result = {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "framework": "falconest-fusion",
        "version": "1.2-experimental",
        "mode": (
            "infinity-primary-conservative-katex-and-table-structure-repair"
        ),
        "policy": {
            "gold_used_for_decisions": False,
            "recognized_text_changed": False,
            "rules": [
                (
                    "promote a short nonnumeric td row to th only when the "
                    "next equal-width row contains numeric data"
                ),
                (
                    "under a promoted header, remove only one interior empty "
                    "cell from a row that is exactly one cell too wide"
                ),
                (
                    "normalize a full-span row that is one column too wide "
                    "and promote a nonnumeric group row immediately above a "
                    "detected column header"
                ),
                (
                    "left-align a subtotal row only when its sole extra "
                    "width consists of empty boundary cells"
                ),
            ],
        },
        "inputs": {
            "source_experiment": str(source_experiment_path),
        },
        "required_inference_profiles": source_experiment.get(
            "required_inference_profiles", []
        ),
        "expected_documents": len(records),
        "completed_documents": len(records),
        "failed_documents": 0,
        "inference_elapsed_seconds": inference_elapsed,
        "postprocess_elapsed_seconds": round(postprocess_elapsed, 6),
        "elapsed_seconds": round(
            inference_elapsed + postprocess_elapsed, 6
        ),
        "repaired_table_operation_count": sum(
            int(record["repair_count"]) for record in records
        ),
        "records": records,
        "created_at": datetime.now(UTC).isoformat(),
    }
    _write_json(output_root / "experiment.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Apply Gold-free, text-preserving HTML table structure repairs "
            "to a completed prediction experiment."
        )
    )
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("source_experiment", type=Path)
    parser.add_argument("output_root", type=Path)
    args = parser.parse_args()
    result = run(
        args.dataset_root.resolve(),
        args.source_experiment.resolve(),
        args.output_root.resolve(),
    )
    print(
        json.dumps(
            {
                "completed_documents": result["completed_documents"],
                "repaired_table_operation_count": result[
                    "repaired_table_operation_count"
                ],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
