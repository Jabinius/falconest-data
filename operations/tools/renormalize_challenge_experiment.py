from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import render_document_outputs
from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document
from pipeline.util import sha256_file


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_experiment", type=Path)
    parser.add_argument("output_profile_root", type=Path)
    parser.add_argument(
        "--normalizer-id",
        default="opendataloader-textblock-recursion-v2",
    )
    args = parser.parse_args()

    source_experiment_path = args.source_experiment.resolve()
    source_experiment = read_json(source_experiment_path)
    output_root = args.output_profile_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"refusing to overwrite {output_root}")
    output_root.mkdir(parents=True)
    collected_outputs_root = output_root / "outputs"
    source_outputs_root_value = source_experiment.get("outputs_root")
    source_outputs_root = (
        Path(source_outputs_root_value).resolve()
        if isinstance(source_outputs_root_value, str)
        and source_outputs_root_value
        else None
    )

    records: list[dict[str, Any]] = []
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    for source_record in source_experiment.get("records") or []:
        document_started = time.perf_counter()
        source = Path(source_record["source"]).resolve()
        source_run_dir = Path(source_record["run_dir"]).resolve()
        raw_root = source_run_dir / "raw"
        stem = source.stem
        structured_path = raw_root / f"{stem}.json"
        markdown_path = raw_root / f"{stem}.md"
        candidate_run_dir = output_root / "runs" / source_record["run_id"]
        status = "FAILED"
        error: str | None = None
        block_count = 0

        if source_record.get("status") not in {"COMPLETED", "NEEDS_REVIEW"}:
            error = (
                "Source conversion was not complete; re-normalization does not "
                "repair or skip converter failures."
            )
        elif not all(
            path.is_file() for path in (source, structured_path, markdown_path)
        ):
            error = "Required source or raw converter artifact is missing."
        else:
            candidate_run_dir.mkdir(parents=True)
            document = normalize_document(
                source=source,
                framework=str(source_experiment.get("framework") or ""),
                version=str(source_experiment.get("version") or ""),
                mode=str(source_experiment.get("mode") or ""),
                structured_path=structured_path,
                markdown_path=markdown_path,
                elapsed_seconds=float(source_record.get("elapsed_seconds") or 0),
                run_id=f"{source_record['run_id']}-normalizer-v2",
                raw_root=raw_root,
            )
            validate_document(document)
            write_json(candidate_run_dir / "document.json", document)
            render_document_outputs(document, candidate_run_dir, raw_root)
            block_count = len(document["blocks"])
            status = "COMPLETED"

        record = {
            **source_record,
            "source_run_dir": str(source_run_dir),
            "run_dir": str(candidate_run_dir),
            "raw_root": str(raw_root),
            "status": status,
            "error": error,
            "renormalization_elapsed_seconds": (
                time.perf_counter() - document_started
            ),
            "block_count": block_count,
        }
        if status == "COMPLETED":
            source_output_value = source_record.get("output")
            source_output = (
                Path(source_output_value).resolve()
                if isinstance(source_output_value, str) and source_output_value
                else None
            )
            relative_output: Path | None = None
            if source_output is not None and source_outputs_root is not None:
                try:
                    relative_output = source_output.relative_to(
                        source_outputs_root
                    )
                except ValueError:
                    relative_output = None
            if relative_output is None:
                relative_output = Path(f"{source_record['id']}.md")
            candidate_output = collected_outputs_root / relative_output
            candidate_output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(candidate_run_dir / "document.md", candidate_output)
            record["output"] = str(candidate_output)
        records.append(record)
        print(
            json.dumps(
                {
                    "id": record["id"],
                    "status": status,
                    "blocks": block_count,
                    "elapsed_seconds": record[
                        "renormalization_elapsed_seconds"
                    ],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    completed = sum(record["status"] == "COMPLETED" for record in records)
    report = {
        "schema_version": "1.0",
        "status": "COMPLETED" if completed == len(records) else "PARTIAL_FAILURE",
        "framework": source_experiment.get("framework"),
        "version": source_experiment.get("version"),
        "mode": (
            f"{source_experiment.get('mode')}+{args.normalizer_id}"
        ),
        "profile": (
            f"{source_experiment.get('profile')}+{args.normalizer_id}"
        ),
        "normalizer_id": args.normalizer_id,
        "source_experiment": str(source_experiment_path),
        "source_experiment_sha256": sha256_file(source_experiment_path),
        "source_conversion_elapsed_seconds": source_experiment.get(
            "elapsed_seconds"
        ),
        "expected_documents": len(records),
        "completed_documents": completed,
        "failed_documents": len(records) - completed,
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "claim_boundary": (
            "This candidate reuses immutable converter raw outputs and changes "
            "only Falconest normalization. Converter inference time is reported "
            "separately and is not erased."
        ),
        "outputs_root": str(collected_outputs_root),
        "records": records,
    }
    write_json(output_root / "experiment.json", report)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
