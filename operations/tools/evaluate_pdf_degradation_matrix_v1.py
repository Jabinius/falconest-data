from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MATRIX = ROOT / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json"
PRIMARY_SEMANTIC_TYPES = {
    "visible_text",
    "reading_order",
    "rtl_logical_order",
    "formula_visible",
    "formula_semantic",
    "table_structure",
    "table_row",
    "image_caption",
}
INTEGRITY_TYPES = {"page_presence", "unicode", "image_resource"}


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _challenge_evaluator():
    path = ROOT / "scripts/evaluate_pdf_richtext_challenge.py"
    spec = importlib.util.spec_from_file_location("evaluate_pdf_richtext_challenge", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolve_from_root(value: str) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def _source_gold(matrix: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
    source_manifest_path = _resolve_from_root(str(matrix["source_suite"]))
    source_manifest = _read(source_manifest_path)
    result: dict[tuple[str, int], dict[str, Any]] = {}
    for document in source_manifest.get("documents") or []:
        if not isinstance(document, dict):
            continue
        document_id = str(document.get("id") or "")
        for page in document.get("pages") or []:
            if isinstance(page, dict):
                result[(document_id, int(page["page_number"]))] = page
    return result


def _semantic_gold_page(source: dict[str, Any]) -> dict[str, Any]:
    gold = copy.deepcopy(source)
    for object_field in ("links", "styles", "form_fields"):
        gold.pop(object_field, None)
    excluded_axes = {
        "font_style_link_selectable_spans",
        "forms_signatures_handwriting_marginalia",
    }
    gold["axes"] = [
        axis for axis in gold.get("axes") or [] if axis not in excluded_axes
    ]
    return gold


def _finish(counter: Counter[str]) -> dict[str, Any]:
    passed = int(counter["passed"])
    failed = int(counter["failed"])
    total = passed + failed
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "fact_check_rate": passed / total if total else None,
    }


def _group_checks(
    checks: list[dict[str, Any]],
    lineage_by_page: dict[int, dict[str, Any]],
    *,
    allowed_types: set[str] | None = None,
) -> dict[str, Any]:
    transforms: dict[str, Counter[str]] = defaultdict(Counter)
    sources: dict[str, Counter[str]] = defaultdict(Counter)
    check_types: dict[str, Counter[str]] = defaultdict(Counter)
    for check in checks:
        if allowed_types is not None and str(check["type"]) not in allowed_types:
            continue
        page = lineage_by_page[int(check["page_number"])]
        status = "passed" if check["passed"] else "failed"
        transforms[str(page["transform"]["id"])][status] += 1
        source_key = f"{page['source_document_id']}:p{int(page['source_page']):03d}"
        sources[source_key][status] += 1
        check_types[str(check["type"])][status] += 1
    return {
        "by_transform": {key: _finish(value) for key, value in sorted(transforms.items())},
        "by_independent_source_page": {key: _finish(value) for key, value in sorted(sources.items())},
        "by_check_type": {key: _finish(value) for key, value in sorted(check_types.items())},
    }


def _gated_exclusion_summary(checks: list[dict[str, Any]]) -> dict[str, Any]:
    visible_by_page: dict[int, bool] = defaultdict(bool)
    for check in checks:
        if check["type"] == "visible_text" and check["passed"]:
            visible_by_page[int(check["page_number"])] = True
    exclusions = [check for check in checks if check["type"] == "excluded_text"]
    eligible = [check for check in exclusions if visible_by_page[int(check["page_number"])]]
    passed = sum(bool(check["passed"]) for check in eligible)
    return {
        "total_declared": len(exclusions),
        "eligible_after_visible_transcription": len(eligible),
        "passed": passed,
        "failed": len(eligible) - passed,
        "fact_check_rate": passed / len(eligible) if eligible else None,
        "not_credited_without_visible_transcription": len(exclusions) - len(eligible),
    }


def evaluate(matrix_path: Path, prediction_path: Path) -> dict[str, Any]:
    matrix = _read(matrix_path.resolve())
    prediction = _read(prediction_path.resolve())
    evaluator = _challenge_evaluator()
    output_pdf = _resolve_from_root(str(matrix["output_pdf"]))
    errors: list[str] = []

    if matrix.get("schema_version") != "falconest-pdf-degradation-matrix-1.0":
        errors.append("unsupported matrix schema")
    actual_pdf_sha = _sha(output_pdf) if output_pdf.is_file() else None
    if actual_pdf_sha != matrix.get("output_pdf_sha256"):
        errors.append("matrix PDF SHA mismatch")
    declared_source = _resolve_from_root(str(prediction.get("source_pdf") or ""))
    if declared_source != output_pdf:
        errors.append("prediction source path does not match matrix PDF")
    if prediction.get("source_pdf_sha256") != matrix.get("output_pdf_sha256"):
        errors.append("prediction source SHA does not match matrix PDF")

    source_gold = _source_gold(matrix)
    lineage = list(matrix.get("page_lineage") or [])
    lineage_by_page = {int(item["output_page"]): item for item in lineage}
    expected_pages = set(range(1, len(lineage) + 1))
    if set(lineage_by_page) != expected_pages:
        errors.append("matrix lineage is not contiguous")

    gold_pages: list[dict[str, Any]] = []
    for item in lineage:
        key = (str(item["source_document_id"]), int(item["source_page"]))
        source = source_gold.get(key)
        if source is None:
            errors.append(f"missing source Gold: {key[0]} p{key[1]}")
            gold_pages.append({"page_number": int(item["output_page"])})
            continue
        if _canonical_sha(source) != item.get("source_page_gold_sha256"):
            errors.append(f"source Gold SHA mismatch: {key[0]} p{key[1]}")
        gold = _semantic_gold_page(source)
        gold["page_number"] = int(item["output_page"])
        gold_pages.append(gold)

    predictions: dict[int, dict[str, Any]] = {}
    duplicate_pages: list[int] = []
    extra_pages: list[int] = []
    for page in prediction.get("pages") or []:
        if not isinstance(page, dict) or not isinstance(page.get("page_number"), int):
            errors.append("prediction page must contain an integer page_number")
            continue
        number = int(page["page_number"])
        if number in predictions:
            duplicate_pages.append(number)
        elif number not in expected_pages:
            extra_pages.append(number)
        else:
            predictions[number] = page
    if duplicate_pages:
        errors.append(f"duplicate prediction pages: {sorted(set(duplicate_pages))}")
    if extra_pages:
        errors.append(f"out-of-scope prediction pages: {sorted(set(extra_pages))}")

    markdown_pages: list[str] = []
    html_pages: list[str] = []
    failed_pages: list[int] = []
    semantic_empty_pages: list[int] = []
    for number in sorted(expected_pages):
        page = predictions.get(number)
        completed = page is not None and page.get("status", "COMPLETED") in {"COMPLETED", "NEEDS_REVIEW"}
        if not completed:
            failed_pages.append(number)
            markdown_pages.append("")
            html_pages.append("")
        else:
            markdown_value = str(page.get("markdown") or page.get("text") or "")
            html_value = str(page.get("html") or "")
            markdown_pages.append(markdown_value)
            html_pages.append(html_value)
            if not markdown_value.strip() and not html_value.strip():
                semantic_empty_pages.append(number)

    raw_root_value = prediction.get("raw_root")
    raw_root = _resolve_from_root(str(raw_root_value)) if raw_root_value else None
    representation = evaluator.evaluate_representation(
        name="degradation_matrix_page_predictions",
        documents=[
            {
                "id": str(matrix["suite_id"]),
                "gold": {"pages": gold_pages},
                "markdown_pages": markdown_pages,
                "html_pages": html_pages,
                "raw_root": raw_root,
            }
        ],
    )
    for page_result in representation["page_results"]:
        item = lineage_by_page[int(page_result["page_number"])]
        page_result.update(
            {
                "source_document_id": item["source_document_id"],
                "source_page": item["source_page"],
                "transform_id": item["transform"]["id"],
            }
        )

    all_checks = representation["checks"]
    primary_checks = [check for check in all_checks if check["type"] in PRIMARY_SEMANTIC_TYPES]
    integrity_checks = [check for check in all_checks if check["type"] in INTEGRITY_TYPES]
    primary_summary = evaluator.summarized_checks(primary_checks)
    integrity_summary = evaluator.summarized_checks(integrity_checks)

    elapsed = prediction.get("elapsed_seconds")
    elapsed_value = float(elapsed) if isinstance(elapsed, (int, float)) else None
    per_100 = elapsed_value * 100.0 / len(lineage) if elapsed_value is not None else None
    score_eligible = not errors
    status = "INVALID" if errors else "COMPLETED_WITH_PAGE_FAILURES" if failed_pages else "COMPLETED"
    report = {
        "schema_version": "falconest-pdf-degradation-evaluation-1.0",
        "status": status,
        "score_eligible": score_eligible,
        "benchmark": {
            "suite_id": matrix["suite_id"],
            "holdout": False,
            "derived_pages": len(lineage),
            "effective_independent_semantic_pages": matrix["summary"]["effective_independent_semantic_pages"],
            "derived_pages_are_not_independent_samples": True,
            "inherited_semantic_axes": matrix["scoring_contract"]["inherited_semantic_axes"],
            "excluded_object_axes": matrix["scoring_contract"]["excluded_object_axes"],
        },
        "conversion_profile": {
            "framework": prediction.get("framework"),
            "version": prediction.get("version"),
            "mode": prediction.get("mode"),
            "elapsed_seconds": elapsed_value,
            "seconds_per_100_pages": per_100,
            "within_1800_seconds_per_100_pages": per_100 < 1800.0 if per_100 is not None else None,
            "timing_authoritative": bool(prediction.get("timing_authoritative", True)),
            "measurement_note": str(prediction.get("measurement_note") or ""),
        },
        "source_audit": {
            "matrix_manifest": str(matrix_path.resolve()),
            "matrix_manifest_sha256": _sha(matrix_path.resolve()),
            "output_pdf": str(output_pdf),
            "expected_pdf_sha256": matrix.get("output_pdf_sha256"),
            "actual_pdf_sha256": actual_pdf_sha,
            "prediction_source_pdf": str(declared_source),
            "passed": not any("PDF" in error or "source" in error for error in errors),
        },
        "page_accounting": {
            "expected": len(lineage),
            "submitted": len(predictions),
            "failed_or_missing": len(failed_pages),
            "failed_or_missing_pages": failed_pages,
            "failed_pages_are_scored_as_empty": True,
            "semantic_empty": len(semantic_empty_pages),
            "semantic_empty_pages": semantic_empty_pages,
            "duplicate_pages": sorted(set(duplicate_pages)),
            "extra_pages": sorted(set(extra_pages)),
        },
        "representation": representation,
        "primary_metric": {
            "name": "semantic_core_fact_check_rate",
            "score": primary_summary["total"]["fact_check_rate"],
            "passed": primary_summary["total"]["passed"],
            "failed": primary_summary["total"]["failed"],
            "total": primary_summary["total"]["total"],
            "excluded_from_primary": [
                "page_presence",
                "unicode",
                "image_resource",
                "excluded_text_without_visible_transcription",
            ],
        },
        "robustness": {
            "semantic_core": {
                "summary": primary_summary,
                **_group_checks(all_checks, lineage_by_page, allowed_types=PRIMARY_SEMANTIC_TYPES),
            },
            "page_and_resource_integrity": {
                "summary": integrity_summary,
                **_group_checks(all_checks, lineage_by_page, allowed_types=INTEGRITY_TYPES),
            },
            "exclusion_safety": _gated_exclusion_summary(all_checks),
            "all_checks_diagnostic_only": {
                "summary": representation["summary"],
                **_group_checks(all_checks, lineage_by_page),
            },
        },
        "evaluation_errors": errors,
        "claim_boundary": (
            "Development-only imaging robustness over seven independent synthetic semantic pages and "
            "42 derived pages. Derived pages are not independent samples. Rasterization removes link, "
            "form, selectable-span and font-object semantics; those axes are excluded. Missing and failed "
            "pages remain in scope and score as empty. The primary score excludes page presence, encoding "
            "cleanliness and resource-preservation checks; hidden-text exclusion receives no credit until "
            "visible transcription exists. This report does not prove real-world generalization."
        ),
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if "\ufffd" in payload:
        raise ValueError("Evaluation report contains U+FFFD")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("prediction", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    args = parser.parse_args()
    if args.report.exists():
        raise FileExistsError(f"refusing to overwrite {args.report}")
    report = evaluate(args.matrix, args.prediction)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], "score_eligible": report["score_eligible"], "primary_metric": report["primary_metric"], "all_checks_diagnostic_only": report["representation"]["summary"]["total"]}, ensure_ascii=False))
    return 0 if report["score_eligible"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
