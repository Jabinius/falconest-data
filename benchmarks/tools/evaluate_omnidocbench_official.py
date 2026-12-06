from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


EVALUATOR_IMAGE = (
    "ghcr.io/zeng-weijun/omnidocbench-eval@"
    "sha256:6116ad72172e763b5c43e963d5efebf2093f2362b975f58156ce4f6c9142e617"
)
EVALUATOR_NETWORK = "none"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _expected_prediction_names(gt_path: Path) -> list[str]:
    pages = _read_json(gt_path)
    if not isinstance(pages, list):
        raise TypeError("OmniDocBench GT must be a list")
    names: list[str] = []
    for page in pages:
        image_path = Path(str(page["page_info"]["image_path"]))
        names.append(image_path.with_suffix(".md").name)
    return names


def _prediction_inventory(
    predictions_root: Path,
    expected_names: list[str],
) -> dict[str, Any]:
    actual = sorted(path.name for path in predictions_root.glob("*.md"))
    expected = sorted(expected_names)
    actual_set = set(actual)
    expected_set = set(expected)
    invalid_utf8: list[str] = []
    invalid_sentinels: list[str] = []
    for name in sorted(actual_set & expected_set):
        path = predictions_root / name
        try:
            value = path.read_bytes().decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            invalid_utf8.append(name)
            continue
        if "\ufffd" in value or "\x00" in value:
            invalid_sentinels.append(name)
    return {
        "expected_count": len(expected),
        "present_count": len(actual_set & expected_set),
        "missing": sorted(expected_set - actual_set),
        "unexpected": sorted(actual_set - expected_set),
        "invalid_utf8": invalid_utf8,
        "invalid_unicode_sentinels": invalid_sentinels,
    }


def evaluate(
    predictions_root: Path,
    gt_path: Path,
    config_path: Path,
    output_root: Path,
    report_path: Path,
    *,
    conversion_experiment_path: Path | None = None,
    timeout_seconds: int = 7200,
    split: str = "dev",
    frozen_holdout_used: bool = False,
) -> dict[str, Any]:
    if output_root.exists():
        raise FileExistsError(
            f"Refusing to overwrite official evaluator output: {output_root}"
        )
    if not predictions_root.is_dir():
        raise FileNotFoundError(predictions_root)
    for required in (gt_path, config_path):
        if not required.is_file():
            raise FileNotFoundError(required)
    expected_names = _expected_prediction_names(gt_path)
    inventory = _prediction_inventory(predictions_root, expected_names)
    output_root.mkdir(parents=True)

    command = [
        "docker",
        "run",
        "--rm",
        "--network",
        EVALUATOR_NETWORK,
        "--entrypoint",
        "bash",
        "-v",
        # The evaluator config intentionally uses the stable container path
        # /workspace/gt/ground_truth.json. Mount the selected GT file at that
        # path directly so callers can evaluate dev-70.json, a frozen holdout,
        # or any other explicitly hashed subset without creating a misleading
        # copy named ground_truth.json beside it.
        f"{gt_path}:/workspace/gt/ground_truth.json:ro",
        "-v",
        f"{predictions_root}:/workspace/data_md/predictions:ro",
        "-v",
        f"{output_root}:/workspace/result",
        "-v",
        f"{config_path}:/workspace/configs/falconest-dev.yaml:ro",
        EVALUATOR_IMAGE,
        "-lc",
        (
            "python pdf_validation.py "
            "--config /workspace/configs/falconest-dev.yaml"
        ),
    ]
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    timed_out = False
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = None
        stdout = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else exc.stdout or ""
        )
        stderr = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else exc.stderr or ""
        )
    elapsed_seconds = time.perf_counter() - started
    (output_root / "docker.stdout.log").write_text(
        stdout, encoding="utf-8", newline="\n"
    )
    (output_root / "docker.stderr.log").write_text(
        stderr, encoding="utf-8", newline="\n"
    )

    summaries = sorted(output_root.glob("*_run_summary.json"))
    metrics = sorted(output_root.glob("*_metric_result.json"))
    official_summary = _read_json(summaries[0]) if len(summaries) == 1 else None
    official_metrics = _read_json(metrics[0]) if len(metrics) == 1 else None
    artifacts = [
        {
            "name": path.name,
            "size_bytes": path.stat().st_size,
            "sha256": _sha256(path),
        }
        for path in sorted(output_root.iterdir())
        if path.is_file()
    ]
    status = (
        "COMPLETED"
        if exit_code == 0
        and not timed_out
        and official_summary is not None
        and official_metrics is not None
        else "FAILED"
    )
    report = {
        "schema_version": "1.0",
        "status": status,
        "benchmark": {
            "name": "opendatalab/OmniDocBench",
            "release": "v1.7",
            "split": split,
            "page_count": len(expected_names),
            "ground_truth": str(gt_path.resolve()),
            "ground_truth_sha256": _sha256(gt_path),
            "frozen_holdout_used": frozen_holdout_used,
        },
        "conversion_experiment": (
            str(conversion_experiment_path.resolve())
            if conversion_experiment_path is not None
            else None
        ),
        "conversion_experiment_sha256": (
            _sha256(conversion_experiment_path)
            if conversion_experiment_path is not None
            else None
        ),
        "prediction_inventory": inventory,
        "evaluator": {
            "image": EVALUATOR_IMAGE,
            "network": EVALUATOR_NETWORK,
            "config": str(config_path.resolve()),
            "config_sha256": _sha256(config_path),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "timeout_seconds": timeout_seconds,
            "started_at": started_at,
            "finished_at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": elapsed_seconds,
        },
        "official_summary": official_summary,
        "official_metrics": official_metrics,
        "artifacts": artifacts,
        "policy": {
            "missing_predictions_removed": False,
            "missing_predictions_evaluated_as_empty": True,
            "conversion_failures_retained": True,
            "official_metrics_recomputed_by_wrapper": False,
            "network_disabled": EVALUATOR_NETWORK == "none",
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the digest-pinned official OmniDocBench evaluator without "
            "dropping missing predictions."
        )
    )
    parser.add_argument("predictions_root", type=Path)
    parser.add_argument("ground_truth", type=Path)
    parser.add_argument("config", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--conversion-experiment", type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--frozen-holdout-used", action="store_true")
    args = parser.parse_args()
    report = evaluate(
        args.predictions_root.resolve(),
        args.ground_truth.resolve(),
        args.config.resolve(),
        args.output_root.resolve(),
        args.report.resolve(),
        conversion_experiment_path=(
            args.conversion_experiment.resolve()
            if args.conversion_experiment is not None
            else None
        ),
        timeout_seconds=args.timeout_seconds,
        split=args.split,
        frozen_holdout_used=args.frozen_holdout_used,
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "prediction_inventory": report["prediction_inventory"],
                "evaluator": report["evaluator"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
