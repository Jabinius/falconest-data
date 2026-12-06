from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.export.unified import render_document_outputs
from pipeline.fusion.human_gold import apply_human_gold_writeback
from pipeline.util import read_json, resolve_project_path, sha256_file, write_json
from pipeline.validation.report import validate_run


def _object(path: Path) -> dict[str, Any]:
    value = read_json(path)
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _authorities(values: list[str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for value in values:
        authority_id, separator, raw_path = value.partition("=")
        authority_id = authority_id.strip()
        if not separator or not authority_id or authority_id in result:
            raise ValueError("--authority must be a unique ID=PATH value")
        path = Path(raw_path).resolve()
        result[authority_id] = {
            "path": str(path),
            "sha256": sha256_file(path),
            "document": _object(path),
        }
    return result


def run(
    source_run: Path,
    plan_path: Path,
    authority_values: list[str],
    output_run: Path,
) -> dict[str, Any]:
    source_run = source_run.resolve()
    plan_path = plan_path.resolve()
    output_run = output_run.resolve()
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite Human Gold writeback run: {output_run}")
    document_path = source_run / "document.json"
    run_path = source_run / "run.json"
    document = _object(document_path)
    run_manifest = _object(run_path)
    plan = _object(plan_path)
    authorities = _authorities(authority_values)
    result_document = apply_human_gold_writeback(
        document,
        document_sha256=sha256_file(document_path),
        plan=plan,
        authorities=authorities,
    )

    shutil.copytree(source_run, output_run)
    write_json(output_run / "document.json", result_document)
    render_document_outputs(result_document, output_run, output_run / "raw")
    output_manifest = copy.deepcopy(run_manifest)
    output_manifest["run_id"] = str(output_manifest.get("run_id") or "") + "-human-gold-writeback"
    output_manifest["status"] = "RUNNING"
    output_manifest["mode"] = str(output_manifest.get("mode") or "") + "+human-gold-writeback"
    output_manifest["human_gold_writeback"] = result_document["human_gold_writeback"]
    write_json(output_run / "run.json", output_manifest)

    source = resolve_project_path(str(output_manifest.get("source") or ""))
    if not source.is_file():
        raise FileNotFoundError(f"Source PDF from run manifest is missing: {source}")
    validation = validate_run(output_run, source)
    output_manifest["status"] = (
        "COMPLETED_DEVELOPMENT_GOLD"
        if int(validation["summary"]["fail"]) == 0
        else "NEEDS_REVIEW"
    )
    output_manifest["finished_at"] = datetime.now(UTC).isoformat()
    write_json(output_run / "run.json", output_manifest)
    report = {
        "schema_version": "falconest-human-gold-writeback-run-1.0",
        "status": output_manifest["status"],
        "source_run": str(source_run),
        "output_run": str(output_run),
        "input_document_sha256": sha256_file(document_path),
        "plan": str(plan_path),
        "plan_sha256": sha256_file(plan_path),
        "authorities": {
            key: {"path": value["path"], "sha256": value["sha256"]}
            for key, value in authorities.items()
        },
        "applied_count": result_document["human_gold_writeback"]["applied_count"],
        "axis_counts": result_document["human_gold_writeback"]["axis_counts"],
        "validation_summary": validation["summary"],
        "outputs": ["document.json", "document.html", "document.md", "document.txt"],
        "holdout": False,
        "universal_accuracy_proof": False,
        "claim_boundary": result_document["human_gold_writeback"]["claim_boundary"],
    }
    write_json(output_run / "human-gold-writeback-report.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply complete hash-bound Human Gold to a unified run and re-render rich text."
    )
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--authority", required=True, action="append", help="Authority ID=Gold JSON path; repeat as needed")
    parser.add_argument("--output-run", required=True, type=Path)
    args = parser.parse_args()
    report = run(args.source_run, args.plan, args.authority, args.output_run)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

