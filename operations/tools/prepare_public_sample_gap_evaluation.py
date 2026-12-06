"""Prepare a strict, candidate-only OmniDocBench evaluation binding.

The output is a 23-page development manifest for the newly acquired public
sample-gap queue.  It checks prediction names, UTF-8 sentinels and source
annotation identity but does not assign a score itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    predictions = args.predictions.resolve()
    acquired_path = root / "benchmarks" / "reports" / "pdf-public-sample-gap-acquired-20260807.json"
    annotation_path = root / "benchmarks" / "external" / "omnidocbench-v1.7" / "pdf-gap-v1-20260807-annotations.json"
    acquired = read_json(acquired_path)
    annotation_bundle = read_json(annotation_path)
    records = acquired.get("records") or []
    annotations = annotation_bundle.get("items") or []
    if acquired.get("status") != "WRAPPED_PIXEL_AUDITED" or acquired.get("score_eligible") is not False:
        raise ValueError("acquired candidate manifest is not in the expected fail-closed state")
    if len(records) != 23 or len(annotations) != 23:
        raise ValueError(f"expected 23 acquired records/annotations, got {len(records)}/{len(annotations)}")
    expected = sorted(
        Path(str(page.get("page_info", {}).get("image_path") or "")).with_suffix(".md").name
        for page in annotations
    )
    actual = sorted(path.name for path in predictions.glob("*.md"))
    expected_set, actual_set = set(expected), set(actual)
    invalid_utf8: list[str] = []
    invalid_sentinels: list[str] = []
    for name in sorted(expected_set & actual_set):
        path = predictions / name
        try:
            text = path.read_bytes().decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            invalid_utf8.append(name)
            continue
        if "\ufffd" in text or "\x00" in text:
            invalid_sentinels.append(name)
    output = (
        args.output.resolve()
        if args.output is not None
        else predictions / "ground-truth-gap-23.json"
    )
    report_path = (
        args.report.resolve()
        if args.report is not None
        else root
        / "benchmarks"
        / "reports"
        / "pdf-public-sample-gap-opendataloader-preflight-20260807.json"
    )
    result = {
        "schema_version": "falconest-public-sample-gap-evaluation-preflight-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": (
            "READY_FOR_OFFICIAL_EVALUATOR"
            if not (set(expected) - actual_set or actual_set - set(expected) or invalid_utf8 or invalid_sentinels)
            else "BLOCKED_PREDICTION_INVENTORY"
        ),
        "benchmark": "opendatalab/OmniDocBench v1.7 public development candidates",
        "pages": len(annotations),
        "holdout": False,
        "score_eligible": False,
        "prediction_inventory": {
            "expected": len(expected_set),
            "present": len(expected_set & actual_set),
            "missing": sorted(expected_set - actual_set),
            "unexpected": sorted(actual_set - expected_set),
            "invalid_utf8": invalid_utf8,
            "invalid_unicode_sentinels": invalid_sentinels,
        },
        "source": {
            "acquired_report": str(acquired_path.relative_to(root)).replace("\\", "/"),
            "acquired_report_sha256": sha256(acquired_path),
            "annotation_manifest": str(annotation_path.relative_to(root)).replace("\\", "/"),
            "annotation_manifest_sha256": sha256(annotation_path),
        },
        "claim_boundary": (
            "This binding is candidate-only and development-only. It does not rank "
            "the tool, authorize a holdout score, or prove universal 100% fidelity."
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(annotations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"status": result["status"], "pages": result["pages"], "present": result["prediction_inventory"]["present"], "missing": len(result["prediction_inventory"]["missing"]), "output": str(report_path)}, ensure_ascii=False))
    return 0 if result["status"] == "READY_FOR_OFFICIAL_EVALUATOR" else 2


if __name__ == "__main__":
    raise SystemExit(main())
