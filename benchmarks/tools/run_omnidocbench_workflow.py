"""Materialize one local parsing workflow and an OmniDocBench prediction set.

The input pages are wrapped, single-page PDFs from the local OmniDocBench
inventory.  They are combined before inference so a document parser sees one
multi-page PDF and can preserve page order.  The official evaluator is kept
separate and is invoked by ``evaluate_omnidocbench_official.py``.
"""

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

from pypdf import PdfReader, PdfWriter

from pipeline.export.unified import document_markdown


ROOT = Path(__file__).resolve().parents[2]


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _pdf_for_page(dataset_root: Path, image_path: str) -> Path:
    candidate = dataset_root / "pdf_pages" / f"{Path(image_path).stem}.pdf"
    if not candidate.is_file():
        raise FileNotFoundError(f"Wrapped PDF is missing for {image_path}: {candidate}")
    return candidate


def _combine_pdfs(paths: list[Path], target: Path) -> None:
    writer = PdfWriter()
    for path in paths:
        reader = PdfReader(str(path), strict=False)
        if len(reader.pages) != 1:
            raise ValueError(f"Expected one page per wrapper PDF: {path}")
        writer.add_page(reader.pages[0])
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as stream:
        writer.write(stream)


def _page_markdown(document: dict[str, Any], run_dir: Path, page: int) -> str:
    blocks = [
        block
        for block in document.get("blocks", [])
        if isinstance(block, dict) and int(block.get("page") or 0) == page
    ]
    if not blocks:
        return ""
    return document_markdown(
        {**document, "blocks": blocks, "rendering": {}},
        run_dir / "raw",
    )


def run(
    dataset_root: Path,
    ground_truth: Path,
    output_root: Path,
    *,
    limit: int,
    framework: str,
    version: str | None,
    mode: str | None,
    timeout_seconds: int,
) -> dict[str, Any]:
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite workflow output: {output_root}")
    records = _read(ground_truth)
    if not isinstance(records, list) or not records:
        raise ValueError("Ground truth must be a non-empty OmniDocBench list")
    selected = records[:limit] if limit > 0 else records
    pdfs = [_pdf_for_page(dataset_root, str(item["page_info"]["image_path"])) for item in selected]
    output_root.mkdir(parents=True)
    source_pdf = output_root / "source.pdf"
    _combine_pdfs(pdfs, source_pdf)
    subset_gt = output_root / "ground_truth.json"
    _write(subset_gt, selected)
    runs_root = output_root / "runs"
    run_id = f"{framework.replace('-', '_')}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    command = [
        sys.executable,
        "-m",
        "pipeline.cli",
        "convert",
        "--framework",
        framework,
        "--mode",
        mode or "offline-routed",
        "--input",
        str(source_pdf),
        "--output-root",
        str(runs_root),
        "--run-id",
        run_id,
    ]
    if version:
        command[command.index("--mode"):command.index("--mode")] = ["--version", version]
    started = time.perf_counter()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )
    (output_root / "workflow.stdout.log").write_text(completed.stdout, encoding="utf-8")
    (output_root / "workflow.stderr.log").write_text(completed.stderr, encoding="utf-8")
    run_dir = runs_root / run_id
    document_path = run_dir / "document.json"
    document = _read(document_path) if document_path.is_file() else {"blocks": []}
    predictions = output_root / "predictions"
    predictions.mkdir()
    prediction_records: list[dict[str, Any]] = []
    for page_number, item in enumerate(selected, 1):
        image_name = Path(str(item["page_info"]["image_path"]))
        prediction = predictions / f"{image_name.stem}.md"
        markdown = _page_markdown(document, run_dir, page_number)
        prediction.write_text(markdown, encoding="utf-8", newline="\n")
        prediction_records.append(
            {
                "page": page_number,
                "image_path": str(item["page_info"]["image_path"]),
                "prediction": prediction.name,
                "sha256": _sha(prediction),
                "empty": not bool(markdown.strip()),
            }
        )
    report = {
        "schema_version": "falconest-omnidocbench-workflow-run-v1",
        "status": "COMPLETED" if completed.returncode == 0 and document_path.is_file() else "FAILED",
        "benchmark": {
            "ground_truth": str(ground_truth.resolve()),
            "ground_truth_sha256": _sha(ground_truth),
            "page_count": len(selected),
            "subset": "prefix",
        },
        "workflow": {
            "framework": framework,
            "version": version,
            "mode": mode or "offline-routed",
            "source_pdf": str(source_pdf.resolve()),
            "source_pdf_sha256": _sha(source_pdf),
            "run_dir": str(run_dir.resolve()),
            "command": command,
            "exit_code": completed.returncode,
            "elapsed_seconds": time.perf_counter() - started,
        },
        "prediction_inventory": {
            "expected_count": len(selected),
            "present_count": len(prediction_records),
            "empty_predictions": sum(bool(item["empty"]) for item in prediction_records),
            "predictions": prediction_records,
        },
    }
    _write(output_root / "workflow-run.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--ground-truth", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=16)
    parser.add_argument("--framework", default="hybrid-workflow")
    parser.add_argument("--version")
    parser.add_argument("--mode", default="offline-routed")
    parser.add_argument("--timeout-seconds", type=int, default=3600)
    args = parser.parse_args()
    report = run(
        args.dataset_root.resolve(),
        args.ground_truth.resolve(),
        args.output_root.resolve(),
        limit=args.limit,
        framework=args.framework,
        version=args.version,
        mode=args.mode,
        timeout_seconds=args.timeout_seconds,
    )
    print(json.dumps({"status": report["status"], "output_root": str(args.output_root.resolve()), "prediction_inventory": report["prediction_inventory"]}, ensure_ascii=False))
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
