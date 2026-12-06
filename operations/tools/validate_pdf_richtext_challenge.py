#!/usr/bin/env python3
"""Validate a generated PDF rich-text challenge without scoring converters.

This script checks source integrity and PDF structure only. Passing it does not
mean that any PDF converter passed the challenge.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf import __version__ as pypdf_version


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_child(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"path escapes challenge root: {relative}")
    return candidate


def field_value_matches(field: dict[str, Any], expected: Any) -> bool:
    actual = field.get("/V")
    if isinstance(expected, bool):
        return str(actual) == ("/Yes" if expected else "/Off")
    return str(actual) == str(expected)


def page_link_targets(page: Any) -> list[str]:
    targets: list[str] = []
    for annotation_ref in page.get("/Annots") or []:
        annotation = annotation_ref.get_object()
        if str(annotation.get("/Subtype")) != "/Link":
            continue
        action = annotation.get("/A")
        if action and action.get("/URI"):
            targets.append(str(action.get("/URI")))
    return targets


def validate_document(root: Path, document: dict[str, Any]) -> dict[str, Any]:
    path = safe_child(root, document["path"])
    errors: list[str] = []
    checks: dict[str, Any] = {}

    checks["exists"] = path.is_file()
    if not checks["exists"]:
        return {
            "id": document["id"],
            "path": document["path"],
            "passed": False,
            "checks": checks,
            "errors": ["PDF does not exist"],
        }

    actual_size = path.stat().st_size
    actual_hash = sha256(path)
    checks["size_bytes"] = {
        "expected": document["size_bytes"],
        "actual": actual_size,
        "passed": actual_size == document["size_bytes"],
    }
    checks["sha256"] = {
        "expected": document["sha256"],
        "actual": actual_hash,
        "passed": actual_hash == document["sha256"],
    }

    reader = PdfReader(path)
    actual_page_count = len(reader.pages)
    checks["page_count"] = {
        "expected": document["page_count"],
        "actual": actual_page_count,
        "passed": actual_page_count == document["page_count"],
    }
    page_records = document.get("pages") or []
    expected_page_numbers = list(range(1, document["page_count"] + 1))
    actual_page_numbers = [page.get("page_number") for page in page_records]
    checks["manifest_page_records"] = {
        "expected": document["page_count"],
        "actual": len(page_records),
        "sequential": actual_page_numbers == expected_page_numbers,
        "passed": (
            len(page_records) == document["page_count"]
            and actual_page_numbers == expected_page_numbers
        ),
    }

    replacement_char_pages: list[int] = []
    empty_text_pages: list[int] = []
    token_failures: list[dict[str, Any]] = []
    link_failures: list[dict[str, Any]] = []
    extracted_text: list[str] = []
    for index, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        extracted_text.append(text)
        if "\ufffd" in text:
            replacement_char_pages.append(index + 1)
        if not text.strip():
            empty_text_pages.append(index + 1)

        page_gold = page_records[index] if index < len(page_records) else {}
        unique_token = page_gold.get("unique_page_token")
        if unique_token and unique_token not in text:
            token_failures.append(
                {"page_number": index + 1, "missing_unique_page_token": unique_token}
            )

        expected_targets = {
            link["target"] for link in page_gold.get("links", []) if link.get("target")
        }
        actual_targets = set(page_link_targets(page))
        missing_targets = sorted(expected_targets - actual_targets)
        if missing_targets:
            link_failures.append(
                {"page_number": index + 1, "missing_targets": missing_targets}
            )

    checks["unicode_extraction_smoke"] = {
        "replacement_char_pages": replacement_char_pages,
        "empty_text_pages": empty_text_pages,
        "passed": not replacement_char_pages and not empty_text_pages,
        "claim_boundary": (
            "Smoke check only; raw pypdf extraction is not the converter benchmark."
        ),
    }
    checks["unique_page_tokens"] = {
        "failures": token_failures,
        "passed": not token_failures,
    }
    checks["link_annotations"] = {
        "failures": link_failures,
        "passed": not link_failures,
    }

    expected_fields = {
        field["name"]: field
        for page in page_records
        for field in page.get("form_fields", [])
    }
    actual_fields = reader.get_fields() or {}
    field_failures: list[dict[str, Any]] = []
    for name, expected_field in expected_fields.items():
        actual_field = actual_fields.get(name)
        if actual_field is None:
            field_failures.append({"name": name, "reason": "missing"})
        elif not field_value_matches(actual_field, expected_field["value"]):
            field_failures.append(
                {
                    "name": name,
                    "reason": "value_mismatch",
                    "expected": expected_field["value"],
                    "actual": str(actual_field.get("/V")),
                }
            )
    checks["acroform_fields"] = {
        "expected_count": len(expected_fields),
        "actual_count": len(actual_fields),
        "failures": field_failures,
        "passed": (
            len(actual_fields) == len(expected_fields) and not field_failures
        ),
    }

    for check_name, check in checks.items():
        if isinstance(check, dict) and check.get("passed") is False:
            errors.append(check_name)
        elif check is False:
            errors.append(check_name)

    return {
        "id": document["id"],
        "path": document["path"],
        "kind": document["kind"],
        "passed": not errors,
        "checks": checks,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("challenge_root", type=Path)
    parser.add_argument("report_path", type=Path)
    args = parser.parse_args()

    root = args.challenge_root.resolve()
    manifest_path = root / "manifest.json"
    raw_manifest = manifest_path.read_bytes()
    manifest_text = raw_manifest.decode("utf-8", errors="strict")
    manifest = json.loads(manifest_text)

    documents = [
        validate_document(root, document) for document in manifest["documents"]
    ]

    actual_summary = {
        "documents": len(manifest["documents"]),
        "pages": sum(item["page_count"] for item in manifest["documents"]),
        "semantic_gold_documents": sum(
            item["kind"] == "synthetic-semantic-challenge"
            for item in manifest["documents"]
        ),
        "semantic_gold_pages": sum(
            item["page_count"]
            for item in manifest["documents"]
            if item["kind"] == "synthetic-semantic-challenge"
        ),
        "performance_documents": sum(
            item["kind"] == "synthetic-performance-and-continuity"
            for item in manifest["documents"]
        ),
        "performance_pages": sum(
            item["page_count"]
            for item in manifest["documents"]
            if item["kind"] == "synthetic-performance-and-continuity"
        ),
    }
    summary_matches = actual_summary == manifest["summary"]

    asset_results: list[dict[str, Any]] = []
    for asset in manifest.get("assets", []):
        path = safe_child(root, asset["path"])
        actual_hash = sha256(path) if path.is_file() else None
        asset_results.append(
            {
                "path": asset["path"],
                "exists": path.is_file(),
                "expected_sha256": asset["sha256"],
                "actual_sha256": actual_hash,
                "passed": path.is_file() and actual_hash == asset["sha256"],
            }
        )

    font_results: list[dict[str, Any]] = []
    for font_name, expected_hash in manifest.get("font_sources", {}).get(
        "sha256", {}
    ).items():
        path = Path(font_name)
        actual_hash = sha256(path) if path.is_file() else None
        font_results.append(
            {
                "path": font_name,
                "exists": path.is_file(),
                "expected_sha256": expected_hash,
                "actual_sha256": actual_hash,
                "passed": path.is_file() and actual_hash == expected_hash,
            }
        )

    all_passed = (
        "\ufffd" not in manifest_text
        and summary_matches
        and all(item["passed"] for item in documents)
        and all(item["passed"] for item in asset_results)
        and all(item["passed"] for item in font_results)
    )
    report = {
        "schema_version": "1.0",
        "status": (
            "VALIDATED_SOURCE_STRUCTURE" if all_passed else "VALIDATION_FAILED"
        ),
        "claim_boundary": (
            "This report validates generated source integrity and PDF structure. "
            "It is not a converter score and is not evidence of real-world "
            "generalization."
        ),
        "challenge_root": str(root),
        "manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(),
        "manifest_utf8_strict": True,
        "manifest_replacement_char": "\ufffd" in manifest_text,
        "summary": {
            "expected": manifest["summary"],
            "actual": actual_summary,
            "passed": summary_matches,
        },
        "documents": documents,
        "assets": asset_results,
        "font_sources": font_results,
        "environment": {
            "python": platform.python_version(),
            "pypdf": pypdf_version,
            "platform": platform.platform(),
        },
        "passed": all_passed,
    }

    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    if args.report_path.exists():
        raise FileExistsError(f"refusing to overwrite {args.report_path}")
    args.report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "passed": report["passed"],
                "documents": len(documents),
                "pages": actual_summary["pages"],
                "report": str(args.report_path.resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
