from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.export.unified import document_markdown


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_freeze(root: Path, freeze: dict[str, Any], freeze_path: Path) -> None:
    if freeze.get("status") != "STRATEGY_FROZEN_GOLD_UNOPENED":
        raise ValueError("Strategy is not frozen")
    for record in freeze["frozen_files"]:
        path = root / record["path"]
        if _sha(path) != record["sha256"]:
            raise RuntimeError(f"Frozen file changed: {record['path']}")
    case_path = Path(freeze["case"])
    if _sha(case_path) != freeze["case_sha256"]:
        raise RuntimeError("Frozen case manifest changed")
    source = Path(freeze["source_pdf"])
    if _sha(source) != freeze["source_pdf_sha256"]:
        raise RuntimeError("Frozen source PDF changed")
    if not freeze_path.is_file():
        raise FileNotFoundError(freeze_path)


def _page_markdown(document: dict[str, Any], run_dir: Path, page: int) -> str:
    blocks = [
        block
        for block in document.get("blocks", [])
        if isinstance(block, dict) and int(block.get("page") or 0) == page
    ]
    if not blocks:
        return ""
    page_document = {**document, "blocks": blocks, "rendering": {}}
    return document_markdown(page_document, run_dir / "raw")


def run(root: Path, freeze_path: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite round output: {output}")
    freeze = _read(freeze_path)
    _verify_freeze(root, freeze, freeze_path)
    case = _read(Path(freeze["case"]))
    output.mkdir(parents=True)
    runs_root = output / "runs"
    predictions_root = output / "predictions"
    logs_root = output / "logs"
    for path in (runs_root, predictions_root, logs_root):
        path.mkdir()

    methods = []
    for candidate in freeze["candidates"]:
        run_id = candidate["id"]
        command = [
            sys.executable,
            "-m",
            "pipeline.cli",
            "convert",
            "--framework",
            candidate["framework"],
            "--version",
            candidate["version"],
            "--mode",
            candidate["mode"],
            "--input",
            freeze["source_pdf"],
            "--output-root",
            str(runs_root),
            "--run-id",
            run_id,
        ]
        stdout_path = logs_root / f"{run_id}.stdout.log"
        stderr_path = logs_root / f"{run_id}.stderr.log"
        started = time.perf_counter()
        timed_out = False
        with stdout_path.open("w", encoding="utf-8", newline="\n") as stdout, stderr_path.open(
            "w", encoding="utf-8", newline="\n"
        ) as stderr:
            try:
                completed = subprocess.run(
                    command,
                    cwd=root,
                    stdout=stdout,
                    stderr=stderr,
                    check=False,
                    timeout=int(candidate["timeout_seconds"]),
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                )
                exit_code = completed.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                exit_code = 124
        wall_seconds = time.perf_counter() - started
        run_dir = runs_root / run_id
        document_path = run_dir / "document.json"
        document = _read(document_path) if document_path.is_file() else {"blocks": []}
        method_predictions = predictions_root / run_id
        method_predictions.mkdir()
        records = []
        for page in case["pages"]:
            prediction = method_predictions / page["prediction_name"]
            markdown = _page_markdown(document, run_dir, int(page["output_page"]))
            prediction.write_text(markdown, encoding="utf-8", newline="\n")
            records.append(
                {
                    "page": page["output_page"],
                    "name": prediction.name,
                    "sha256": _sha(prediction),
                    "empty": not bool(markdown.strip()),
                }
            )
        methods.append(
            {
                **candidate,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "wall_seconds": wall_seconds,
                "within_1800_seconds": wall_seconds < 1800,
                "run_dir": str(run_dir.resolve()),
                "document_sha256": _sha(document_path) if document_path.is_file() else None,
                "stdout_sha256": _sha(stdout_path),
                "stderr_sha256": _sha(stderr_path),
                "prediction_count": len(records),
                "empty_predictions": sum(record["empty"] for record in records),
                "predictions": records,
            }
        )
    seal = {
        "schema_version": "omnidocbench-holdout-prediction-seal-v1",
        "status": "PREDICTIONS_SEALED_GOLD_UNOPENED",
        "round_id": freeze["round_id"],
        "created_at": datetime.now(UTC).isoformat(),
        "freeze": str(freeze_path.resolve()),
        "freeze_sha256": _sha(freeze_path),
        "case_sha256": freeze["case_sha256"],
        "page_count": case["page_count"],
        "gold_opened": False,
        "methods": methods,
        "claim_boundary": (
            "All 50 predictions, including empty outputs from failures, were sealed "
            "before Gold was parsed. The same-round artifacts may not be regenerated."
        ),
    }
    seal_path = output / "prediction-seal.json"
    seal_path.write_text(
        json.dumps(seal, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return seal


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--freeze", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    seal = run(args.root.resolve(), args.freeze.resolve(), args.output.resolve())
    print(json.dumps({"status": seal["status"], "methods": len(seal["methods"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
