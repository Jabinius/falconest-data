from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SUCCESS = {"COMPLETED", "NEEDS_REVIEW"}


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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _short_input_name(source: Path) -> str:
    return f"source-{_sha256(source)[:16]}{source.suffix.lower() or '.pdf'}"


def recover(
    primary_experiment_path: Path,
    recovery_root: Path,
    merged_experiment_path: Path,
    *,
    per_document_timeout: int,
    work_root: Path | None = None,
) -> dict[str, Any]:
    primary = _read_json(primary_experiment_path)
    if primary.get("status") == "RUNNING":
        raise RuntimeError("Primary experiment is still running")
    primary_records = primary.get("records")
    if not isinstance(primary_records, list):
        raise TypeError("Primary experiment records are invalid")
    failed = [
        record
        for record in primary_records
        if isinstance(record, dict) and record.get("status") not in SUCCESS
    ]
    if recovery_root.exists():
        raise FileExistsError(f"Refusing to overwrite recovery: {recovery_root}")

    staged_root = recovery_root / "staged-inputs"
    runs_root = work_root.resolve() if work_root is not None else recovery_root / "runs"
    logs_root = recovery_root / "logs"
    if runs_root.exists():
        raise FileExistsError(f"Refusing to overwrite recovery work root: {runs_root}")
    staged_root.mkdir(parents=True)
    runs_root.mkdir(parents=True)
    logs_root.mkdir()
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(PROJECT_ROOT)
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    recovery_records: list[dict[str, Any]] = []

    for index, original in enumerate(failed, start=1):
        source = Path(str(original["source"])).resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Failed source is missing: {source}")
        source_sha256 = _sha256(source)
        staged = staged_root / _short_input_name(source)
        shutil.copyfile(source, staged)
        if _sha256(staged) != source_sha256:
            raise ValueError(f"Staged source hash mismatch: {source}")

        retry_run_id = f"{original['run_id']}-short-retry"
        retry_run_dir = runs_root / retry_run_id
        command = [
            sys.executable,
            "-m",
            "pipeline.cli",
            "convert",
            "--framework",
            str(primary["framework"]),
            "--mode",
            str(primary["mode"]),
            "--input",
            str(staged),
            "--output-root",
            str(runs_root),
            "--run-id",
            retry_run_id,
        ]
        if primary.get("version"):
            command.extend(["--version", str(primary["version"])])
        item_started = time.perf_counter()
        status = "FAILED"
        error: str | None = None
        exit_code: int | None = None
        try:
            completed = subprocess.run(
                command,
                cwd=PROJECT_ROOT,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=per_document_timeout,
            )
            exit_code = completed.returncode
            (logs_root / f"{retry_run_id}.stdout.log").write_text(
                completed.stdout, encoding="utf-8", newline="\n"
            )
            (logs_root / f"{retry_run_id}.stderr.log").write_text(
                completed.stderr, encoding="utf-8", newline="\n"
            )
            metadata = (
                _read_json(retry_run_dir / "run.json")
                if (retry_run_dir / "run.json").is_file()
                else {}
            )
            status = str(
                metadata.get("status")
                or ("COMPLETED" if completed.returncode == 0 else "FAILED")
            )
            error = metadata.get("error")
            if completed.returncode != 0 and not error:
                error = completed.stderr[-2000:].strip()
        except subprocess.TimeoutExpired:
            error = f"Per-document timeout after {per_document_timeout} seconds"

        destination = Path(str(original["output"])).resolve()
        retry_markdown = retry_run_dir / "document.md"
        if status in SUCCESS and retry_markdown.is_file():
            if destination.exists():
                raise FileExistsError(
                    f"Refusing to overwrite existing prediction: {destination}"
                )
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(retry_markdown, destination)
        recovery_record = {
            "index": index,
            "id": original["id"],
            "category": original.get("category"),
            "source": str(source),
            "source_sha256": source_sha256,
            "staged_source": str(staged),
            "staged_source_sha256": _sha256(staged),
            "original_run_id": original["run_id"],
            "original_status": original["status"],
            "original_error": original.get("error"),
            "retry_run_id": retry_run_id,
            "retry_run_dir": str(retry_run_dir),
            "output": str(destination),
            "status": status,
            "exit_code": exit_code,
            "elapsed_seconds": time.perf_counter() - item_started,
            "error": error,
            "content_changed_for_retry": False,
            "filename_changed_for_retry": True,
        }
        recovery_records.append(recovery_record)
        _write_json(
            recovery_root / "experiment.json",
            {
                "schema_version": "1.0",
                "status": "RUNNING",
                "policy": {
                    "failed_pages_skipped": False,
                    "source_bytes_changed": False,
                    "only_input_filename_shortened": True,
                    "short_work_root_used": work_root is not None,
                },
                "work_root": str(runs_root),
                "expected_documents": len(failed),
                "completed_documents": sum(
                    record["status"] in SUCCESS
                    for record in recovery_records
                ),
                "records": recovery_records,
            },
        )
        print(
            json.dumps(
                {
                    "index": index,
                    "total": len(failed),
                    "id": original["id"],
                    "status": status,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    recovery_completed = sum(
        record["status"] in SUCCESS for record in recovery_records
    )
    recovery = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if recovery_completed == len(failed)
            else "PARTIAL_FAILURE"
        ),
        "framework": primary.get("framework"),
        "version": primary.get("version"),
        "mode": primary.get("mode"),
        "primary_experiment": str(primary_experiment_path.resolve()),
        "policy": {
            "failed_pages_skipped": False,
            "source_bytes_changed": False,
            "only_input_filename_shortened": True,
            "short_work_root_used": work_root is not None,
            "original_failures_retained": True,
        },
        "work_root": str(runs_root),
        "expected_documents": len(failed),
        "completed_documents": recovery_completed,
        "failed_documents": len(failed) - recovery_completed,
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "records": recovery_records,
    }
    _write_json(recovery_root / "experiment.json", recovery)

    recovery_by_id = {
        str(record["id"]): record for record in recovery_records
    }
    merged_records: list[dict[str, Any]] = []
    for original in primary_records:
        merged = dict(original)
        retry = recovery_by_id.get(str(original["id"]))
        if retry is not None:
            merged["primary_status"] = original["status"]
            merged["primary_error"] = original.get("error")
            merged["recovery"] = retry
            merged["status"] = (
                "COMPLETED"
                if retry["status"] in SUCCESS
                else str(retry["status"])
            )
            merged["error"] = retry.get("error")
        merged_records.append(merged)
    completed = sum(
        record["status"] in SUCCESS for record in merged_records
    )
    merged_experiment = {
        **{
            key: value
            for key, value in primary.items()
            if key not in {"records", "status", "completed_documents", "failed_documents"}
        },
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if completed == len(merged_records)
            else "PARTIAL_FAILURE"
        ),
        "primary_experiment": str(primary_experiment_path.resolve()),
        "short_path_recovery_experiment": str(
            (recovery_root / "experiment.json").resolve()
        ),
        "policy": {
            "failed_pages_skipped": False,
            "source_bytes_changed_for_recovery": False,
            "only_failed_input_filenames_shortened": True,
            "short_work_root_used": work_root is not None,
            "original_failure_evidence_retained": True,
        },
        "recovery_work_root": str(runs_root),
        "expected_documents": len(merged_records),
        "completed_documents": completed,
        "failed_documents": len(merged_records) - completed,
        "primary_elapsed_seconds": primary.get("elapsed_seconds"),
        "recovery_elapsed_seconds": recovery["elapsed_seconds"],
        "elapsed_seconds": float(primary.get("elapsed_seconds") or 0.0)
        + float(recovery["elapsed_seconds"]),
        "records": merged_records,
    }
    _write_json(merged_experiment_path, merged_experiment)
    return merged_experiment


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Retry every failed development page through a byte-identical "
            "short input filename and retain both failure and recovery evidence."
        )
    )
    parser.add_argument("primary_experiment", type=Path)
    parser.add_argument("recovery_root", type=Path)
    parser.add_argument("merged_experiment", type=Path)
    parser.add_argument("--per-document-timeout", type=int, default=1800)
    parser.add_argument(
        "--work-root",
        type=Path,
        help=(
            "Optional short, isolated run directory. This is useful on Windows "
            "when nested MinerU image paths would exceed MAX_PATH."
        ),
    )
    args = parser.parse_args()
    result = recover(
        args.primary_experiment.resolve(),
        args.recovery_root.resolve(),
        args.merged_experiment.resolve(),
        per_document_timeout=args.per_document_timeout,
        work_root=args.work_root.resolve() if args.work_root else None,
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "completed_documents": result["completed_documents"],
                "failed_documents": result["failed_documents"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if result["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
