from __future__ import annotations

import argparse
import hashlib
import json
import re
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


def block_text(block: dict[str, Any]) -> str:
    values = [
        block.get("markdown"),
        block.get("text"),
        block.get("latex"),
        block.get("caption"),
    ]
    table = block.get("table")
    if isinstance(table, dict):
        values.extend([table.get("markdown"), table.get("tsv")])
    image = block.get("image")
    if isinstance(image, dict):
        values.extend([image.get("alt"), image.get("caption")])
    return "\n".join(str(value) for value in values if value)


COPY_BUTTON_PATTERN = re.compile(
    r'<button\b[^>]*\bclass="[^"]*\bblock-copy\b[^"]*"[^>]*>',
    flags=re.IGNORECASE,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("challenge_manifest", type=Path)
    parser.add_argument("performance_manifest", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()

    challenge_manifest_path = args.challenge_manifest.resolve()
    performance_manifest_path = args.performance_manifest.resolve()
    experiment_path = args.experiment.resolve()
    challenge = read_json(challenge_manifest_path)
    performance = read_json(performance_manifest_path)
    experiment = read_json(experiment_path)
    gold_documents = {item["id"]: item for item in challenge["documents"]}
    records = {item["id"]: item for item in experiment.get("records") or []}
    budget = float(performance["time_budget_seconds_per_100_pages"])

    documents: list[dict[str, Any]] = []
    total_pages = 0
    total_document_seconds = 0.0
    all_checks_passed = True
    for item in performance["items"]:
        document_id = item["id"]
        gold = gold_documents[document_id]
        record = records.get(document_id) or {}
        source = Path(record.get("source") or "").resolve()
        run_dir = Path(record.get("run_dir") or "").resolve()
        expected_pages = int(item["page_count"])
        elapsed = float(record.get("elapsed_seconds") or 0)
        total_pages += expected_pages
        total_document_seconds += elapsed

        output_paths = {
            "json": run_dir / "document.json",
            "markdown": run_dir / "document.md",
            "html": run_dir / "document.html",
            "text": run_dir / "document.txt",
        }
        missing_outputs = [
            name for name, path in output_paths.items() if not path.is_file()
        ]
        document = (
            read_json(output_paths["json"])
            if output_paths["json"].is_file()
            else {}
        )
        markdown = (
            output_paths["markdown"].read_text(
                encoding="utf-8", errors="strict"
            )
            if output_paths["markdown"].is_file()
            else ""
        )
        html = (
            output_paths["html"].read_text(encoding="utf-8", errors="strict")
            if output_paths["html"].is_file()
            else ""
        )
        text = (
            output_paths["text"].read_text(encoding="utf-8", errors="strict")
            if output_paths["text"].is_file()
            else ""
        )
        blocks = [
            block
            for block in document.get("blocks") or []
            if isinstance(block, dict)
        ]
        by_page: dict[int, list[str]] = {}
        for block in blocks:
            page = block.get("page")
            if isinstance(page, int):
                by_page.setdefault(page, []).append(block_text(block))

        page_checks: list[dict[str, Any]] = []
        ordered_tokens: list[str] = []
        for page_gold in gold["pages"]:
            page_number = int(page_gold["page_number"])
            page_value = "\n".join(by_page.get(page_number, []))
            required = list(page_gold.get("must_include") or [])
            token_results = [token in page_value for token in required]
            if required:
                ordered_tokens.append(required[0])
            page_checks.append(
                {
                    "page_number": page_number,
                    "represented": page_number in by_page,
                    "required_tokens": required,
                    "token_results": token_results,
                    "passed": (
                        page_number in by_page
                        and bool(required)
                        and all(token_results)
                    ),
                }
            )

        token_positions = [markdown.find(token) for token in ordered_tokens]
        document_checks = {
            "conversion_completed": record.get("status")
            in {"COMPLETED", "NEEDS_REVIEW"},
            "source_hash_matches": source.is_file()
            and sha256(source) == item["sha256"],
            "outputs_complete": not missing_outputs,
            "source_page_count_matches": (
                document.get("source", {}).get("page_count") == expected_pages
            ),
            "represented_pages_complete": set(by_page)
            == set(range(1, expected_pages + 1)),
            "page_continuity_gold_passed": all(
                page["passed"] for page in page_checks
            ),
            "markdown_page_order": (
                all(position >= 0 for position in token_positions)
                and token_positions == sorted(token_positions)
            ),
            "unicode_clean": all(
                "\ufffd" not in value
                for value in (
                    json.dumps(document, ensure_ascii=False),
                    markdown,
                    html,
                    text,
                )
            ),
            "html_has_copy_control_per_block": (
                len(COPY_BUTTON_PATTERN.findall(html)) == len(blocks)
                and len(blocks) > 0
            ),
            "time_budget_passed": 0 < elapsed < budget,
        }
        passed = all(document_checks.values())
        all_checks_passed = all_checks_passed and passed
        documents.append(
            {
                "id": document_id,
                "expected_pages": expected_pages,
                "represented_pages": len(by_page),
                "block_count": len(blocks),
                "copy_control_count": len(COPY_BUTTON_PATTERN.findall(html)),
                "elapsed_seconds": elapsed,
                "seconds_per_100_pages": elapsed / expected_pages * 100,
                "budget_seconds_per_100_pages": budget,
                "missing_outputs": missing_outputs,
                "checks": document_checks,
                "page_checks_passed": sum(
                    page["passed"] for page in page_checks
                ),
                "page_checks_total": len(page_checks),
                "failed_pages": [
                    page for page in page_checks if not page["passed"]
                ],
                "passed": passed,
            }
        )

    wall_seconds = float(experiment.get("elapsed_seconds") or 0)
    wall_seconds_per_100 = wall_seconds / total_pages * 100 if total_pages else 0
    report = {
        "schema_version": "1.0",
        "status": "COMPLETED" if all_checks_passed else "FAILED",
        "benchmark": {
            "suite_id": performance["suite_id"],
            "documents": len(performance["items"]),
            "pages": total_pages,
            "semantic_gold": False,
            "gold_scope": (
                "page count, unique page token, previous/next continuity, "
                "output integrity, Unicode, copy controls, and runtime"
            ),
            "holdout": False,
            "public_benchmark": False,
        },
        "claim_boundary": (
            "This report proves only continuity, artifact integrity, copy-control "
            "presence, and runtime on four deterministic 100-page documents. It "
            "does not assign a full semantic accuracy score."
        ),
        "conversion_profile": {
            "framework": experiment.get("framework"),
            "version": experiment.get("version"),
            "mode": experiment.get("mode"),
            "status": experiment.get("status"),
        },
        "time_budget": {
            "requirement": "strictly less than 30 minutes per 100 pages",
            "budget_seconds_per_100_pages": budget,
            "document_elapsed_seconds_sum": total_document_seconds,
            "wall_elapsed_seconds": wall_seconds,
            "wall_seconds_per_100_pages": wall_seconds_per_100,
            "wall_budget_passed": 0 < wall_seconds_per_100 < budget,
            "all_documents_budget_passed": all(
                document["checks"]["time_budget_passed"]
                for document in documents
            ),
        },
        "summary": {
            "documents_passed": sum(document["passed"] for document in documents),
            "documents_total": len(documents),
            "pages_continuity_passed": sum(
                document["page_checks_passed"] for document in documents
            ),
            "pages_total": total_pages,
            "blocks": sum(document["block_count"] for document in documents),
            "copy_controls": sum(
                document["copy_control_count"] for document in documents
            ),
            "invalid_unicode_documents": sum(
                not document["checks"]["unicode_clean"]
                for document in documents
            ),
            "conversion_failures": sum(
                not document["checks"]["conversion_completed"]
                for document in documents
            ),
        },
        "documents": documents,
        "inputs": {
            "challenge_manifest": str(challenge_manifest_path),
            "challenge_manifest_sha256": sha256(challenge_manifest_path),
            "performance_manifest": str(performance_manifest_path),
            "performance_manifest_sha256": sha256(performance_manifest_path),
            "experiment": str(experiment_path),
            "experiment_sha256": sha256(experiment_path),
        },
    }
    if not report["time_budget"]["wall_budget_passed"]:
        report["status"] = "FAILED"
    args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.report.exists():
        raise FileExistsError(f"refusing to overwrite {args.report}")
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "documents": report["summary"]["documents_passed"],
                "pages": report["summary"]["pages_continuity_passed"],
                "wall_seconds_per_100_pages": wall_seconds_per_100,
                "copy_controls": report["summary"]["copy_controls"],
                "report": str(args.report.resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
