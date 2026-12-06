from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.util import PROJECT_ROOT, read_json, write_json
from pipeline.validation.semantic_probes import probe_pdf_semantic_risks


MATRIX_ROOT = (
    PROJECT_ROOT / "benchmarks" / "runs" / "pdfjs-structure-matrix-v2-20260804"
)
SOURCE_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "pdfjs-structure-v1"
OUTPUT = (
    PROJECT_ROOT
    / "benchmarks"
    / "reports"
    / "pdfjs-structure-semantic-risk-probes-v2-20260804.json"
)


def main() -> int:
    rows: list[dict[str, Any]] = []
    code_counts: Counter[str] = Counter()
    for run_dir in sorted(
        MATRIX_ROOT.glob("*-resilient-local-pdf-1.1.0-semantic-first-safe-fallback")
    ):
        document = read_json(run_dir / "document.json")
        if not isinstance(document, dict):
            continue
        source = SOURCE_ROOT / str(document.get("source", {}).get("file_name") or "")
        probe = probe_pdf_semantic_risks(source, document)
        for item in [*probe["critical"], *probe["warnings"]]:
            code_counts[str(item["code"])] += 1
        recalls = [
            float(item["native_token_recall"])
            for item in probe["page_anchors"]
            if item.get("native_token_recall") is not None
        ]
        rows.append(
            {
                "sample": source.name,
                "source_sha256": document.get("source", {}).get("sha256"),
                "pages": document.get("source", {}).get("page_count"),
                "run_id": document.get("run_id"),
                "selected_route": document.get("conversion_route", {}).get(
                    "selected"
                ),
                "probe_status": probe["status"],
                "critical_count": probe["critical_count"],
                "warning_count": probe["warning_count"],
                "minimum_native_token_recall": min(recalls) if recalls else None,
                "critical": probe["critical"],
                "warnings": probe["warnings"],
                "page_anchors": probe["page_anchors"],
            }
        )

    critical_documents = sum(bool(row["critical_count"]) for row in rows)
    warning_only_documents = sum(
        not row["critical_count"] and bool(row["warning_count"]) for row in rows
    )
    report = {
        "schema_version": "pdfjs-structure-semantic-risk-probes-v2",
        "status": "COMPLETED_NOT_SEMANTIC_GOLD",
        "summary": {
            "documents": len(rows),
            "pages": sum(int(row["pages"] or 0) for row in rows),
            "critical_documents": critical_documents,
            "warning_only_documents": warning_only_documents,
            "probe_pass_documents": len(rows)
            - critical_documents
            - warning_only_documents,
            "risk_code_counts": dict(sorted(code_counts.items())),
            "gold_used": False,
            "content_replaced": False,
        },
        "review_queue": [
            {
                "sample": row["sample"],
                "source_sha256": row["source_sha256"],
                "critical": [item["code"] for item in row["critical"]],
                "warnings": [item["code"] for item in row["warnings"]],
            }
            for row in rows
            if row["critical_count"] or row["warning_count"]
        ],
        "documents": rows,
        "claim_boundary": (
            "These deterministic Gold-free probes detect omissions and unproved PDF "
            "semantics. They do not score semantic correctness and PASS is not 100%."
        ),
    }
    write_json(OUTPUT, report)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
