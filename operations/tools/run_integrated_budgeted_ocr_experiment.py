from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import _read
from operations.tools.run_budgeted_ocr_specialist_scheduler import schedule


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--glm-calibration", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--glm-python", required=True, type=Path)
    parser.add_argument("--docker", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--container", default="paddle-vllm")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output}")
    output.mkdir(parents=True)
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    paddle_runs = output / "paddle-runs"
    paddle_run_id = "paddle-v1.3-fresh"
    calibration = _read(args.glm_calibration.resolve() / "experiment.json")
    status = "FAILED"
    error = ""
    selected_pages: list[int] = []
    output_ready_seconds = 0.0
    try:
        _run(
            [
                sys.executable,
                "-m",
                "pipeline.cli",
                "convert",
                "--framework",
                "resilient-local-pdf",
                "--version",
                "1.3.0",
                "--mode",
                "semantic-first-scan-document-fallback",
                "--input",
                str(args.pdf.resolve()),
                "--output-root",
                str(paddle_runs),
                "--run-id",
                paddle_run_id,
            ],
            root,
        )
        paddle_run_dir = paddle_runs / paddle_run_id
        paddle_document = _read(paddle_run_dir / "document.json")
        paddle_run = _read(paddle_run_dir / "run.json")
        plan = schedule(
            paddle_document=paddle_document,
            paddle_run=paddle_run,
            glm_experiment=calibration,
            glm_calibration_experiment=calibration,
        )
        selected_pages = list(plan["selected_pages"])
        _write(output / "scheduler-plan.json", plan)
        glm_output = output / "glm-selected"
        _run([str(args.docker.resolve()), "stop", args.container], root)
        try:
            glm_command = [
                str(args.glm_python.resolve()),
                "-m",
                "scripts.run_glm_ocr_selected_pdf_pages",
                "--pdf",
                str(args.pdf.resolve()),
                "--model-dir",
                str(args.model_dir.resolve()),
                "--output",
                str(glm_output),
                "--dpi",
                "300",
                "--max-new-tokens",
                "8192",
            ]
            for page in selected_pages:
                glm_command.extend(["--page", str(page)])
            _run(glm_command, root)
        finally:
            _run([str(args.docker.resolve()), "start", args.container], root)
        glm_selected = _read(glm_output / "experiment.json")
        candidate = schedule(
            paddle_document=paddle_document,
            paddle_run=paddle_run,
            glm_experiment=glm_selected,
            glm_calibration_experiment=calibration,
        )
        _write(output / "candidate.json", candidate)
        output_ready_seconds = time.perf_counter() - started
        status = "COMPLETED_NOT_PROMOTED"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report = {
            "schema_version": "integrated-budgeted-ocr-experiment-v1",
            "status": status,
            "started_at": started_at,
            "finished_at": datetime.now(UTC).isoformat(),
            "source": str(args.pdf.resolve()),
            "selected_pages": selected_pages,
            "output_ready_seconds": output_ready_seconds,
            "wall_seconds_including_cleanup": time.perf_counter() - started,
            "extrapolated_output_ready_seconds_per_100_pages": (
                output_ready_seconds / 20 * 100 if output_ready_seconds else None
            ),
            "within_1800_seconds_by_20_page_linear_extrapolation": (
                output_ready_seconds / 20 * 100 < 1800
                if output_ready_seconds
                else False
            ),
            "error": error,
            "policy": {
                "gold_used_for_selection": False,
                "all_unselected_pages_keep_paddle": True,
                "fresh_paddle_run": True,
                "fresh_selected_glm_run": True,
                "cached_glm_used_only_for_timing_calibration": True,
            },
            "promoted": False,
            "holdout": False,
            "claim_boundary": (
                "This is a fresh integrated 20-page development run. Its 100-page value is "
                "still a linear extrapolation, not a fresh 100-page measurement."
            ),
        }
        _write(output / "experiment.json", report)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
