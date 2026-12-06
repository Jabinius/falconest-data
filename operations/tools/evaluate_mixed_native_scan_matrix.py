from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import (
    _longest_contiguous_ratio,
    _page_outputs,
    _read,
    evaluate_run,
    normalize_text,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_anchors(text: str) -> list[str]:
    anchors: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        value = normalize_text(line)
        if len(value) < 12 or value in seen:
            continue
        seen.add(value)
        anchors.append(value)
    return anchors


def native_coverage(
    document: dict[str, Any], native_pages: list[dict[str, Any]]
) -> dict[str, Any]:
    outputs = _page_outputs(document)
    total = strict = fuzzy = 0
    represented = 0
    pages = []
    for record in native_pages:
        page = int(record["page"])
        output = normalize_text(outputs.get(page, ""))
        anchors = native_anchors(str(record.get("native_text") or ""))
        page_strict = sum(anchor in output for anchor in anchors)
        page_fuzzy = sum(
            anchor in output or _longest_contiguous_ratio(anchor, output) >= 0.9
            for anchor in anchors
        )
        total += len(anchors)
        strict += page_strict
        fuzzy += page_fuzzy
        represented += int(bool(output))
        pages.append(
            {
                "page": page,
                "anchors": len(anchors),
                "strict": page_strict,
                "fuzzy_90": page_fuzzy,
                "output_nonempty": bool(output),
            }
        )
    return {
        "scope": "source-derived-native-text-coverage-anchor-not-semantic-gold",
        "pages": len(native_pages),
        "represented_pages": represented,
        "anchors": total,
        "strict": strict,
        "fuzzy_90": fuzzy,
        "strict_anchor_recall": strict / total if total else None,
        "fuzzy_90_anchor_recall": fuzzy / total if total else None,
        "page_results": pages,
    }


def evaluate(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    scan_pages = [item for item in manifest["pages"] if item["kind"] == "scan"]
    native_pages = [item for item in manifest["pages"] if item["kind"] == "native"]
    base = evaluate_run(run_dir, scan_pages)
    scan_text = base.pop("overall")
    document = _read(run_dir / "document.json")
    route = document.get("conversion_route", {})
    expected_scan_pages = [int(item["page"]) for item in scan_pages]
    observed_scan_pages = (
        route.get("scan_profile", {}).get("scan_candidate_pages", [])
        if isinstance(route, dict)
        else []
    )
    return {
        **base,
        "scan_text": scan_text,
        "native_text_coverage": native_coverage(document, native_pages),
        "routing": {
            "selected": route.get("selected"),
            "expected_scan_pages": expected_scan_pages,
            "observed_scan_pages": observed_scan_pages,
            "exact_page_classification": observed_scan_pages == expected_scan_pages,
            "page_fusion_completed": bool(route.get("page_fusion_completed")),
            "gold_used": bool(route.get("gold_used")),
        },
        "page_fusion": document.get("page_fusion"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--run-id", action="append", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    case = args.case.resolve()
    manifest_path = case / "manifest.json"
    manifest = _read(manifest_path)
    runs_root = args.runs_root.resolve()
    results = [evaluate(runs_root / run_id, manifest) for run_id in args.run_id]
    report = {
        "schema_version": "mixed-native-scan-method-matrix-v1",
        "status": "COMPLETED_DEVELOPMENT_DUAL_SCOPE_ONLY",
        "created_at": datetime.now(UTC).isoformat(),
        "case": str(case),
        "case_manifest_sha256": _sha(manifest_path),
        "source_pdf_sha256": manifest["source_pdf_sha256"],
        "pages": manifest["selection"]["pages"],
        "native_pages": manifest["selection"]["native_pages"],
        "scan_pages": manifest["selection"]["scan_pages"],
        "results": results,
        "holdout": False,
        "full_richtext_score_eligible": False,
        "claim_boundary": manifest["claim_boundary"],
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "results": [
                    {
                        "run_id": item["run_id"],
                        "scan_strict": item["scan_text"]["strict_span_recall"],
                        "scan_fuzzy_90": item["scan_text"][
                            "fuzzy_90_span_recall"
                        ],
                        "native_strict": item["native_text_coverage"][
                            "strict_anchor_recall"
                        ],
                        "represented_pages": item["represented_pages"],
                        "seconds": item["end_to_end_seconds"],
                    }
                    for item in results
                ],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
