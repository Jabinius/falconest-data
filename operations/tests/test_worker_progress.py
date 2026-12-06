from __future__ import annotations

import json
from pathlib import Path

from worker.service import ComputeWorker


ROOT = Path(__file__).resolve().parents[2]


def test_pdf_page_count_uses_actual_document() -> None:
    source = ROOT / "benchmarks" / "cases" / "smoke" / "source.pdf"
    assert ComputeWorker._page_count(source) == 1


def test_completed_pages_counts_distinct_page_indexes(tmp_path: Path) -> None:
    content = [
        {"page_idx": 0, "type": "text"},
        {"page_idx": 0, "type": "formula"},
        {"page_idx": 1, "type": "text"},
    ]
    (tmp_path / "content_list.json").write_text(
        json.dumps(content), encoding="utf-8"
    )
    assert ComputeWorker._completed_pages(tmp_path, 12) == 2
