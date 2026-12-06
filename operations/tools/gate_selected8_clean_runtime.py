#!/usr/bin/env python3
"""Gate the frozen selected-8 runtime before any GPU work starts.

This is intentionally a preflight gate, not a timing result.  It refuses to
start the expensive specialist run while the desktop GPU is under shared load,
so a measured wall clock cannot be misreported as an authoritative benchmark.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "benchmarks/cases/budgeted-structure-mineru-selected8-runtime-20260805/manifest.json"
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/budgeted-structure-selected8-runtime-gate-20260806.json"


def read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def gpu_sample(executable: str | None) -> list[dict[str, Any]]:
    if not executable:
        return []
    result = subprocess.run(
        [
            executable,
            "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=False,
    )
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(csv.reader(result.stdout.splitlines())):
        if len(row) != 5:
            continue
        try:
            rows.append(
                {
                    "index": index,
                    "name": row[0].strip(),
                    "memory_total_mib": int(row[1]),
                    "memory_used_mib": int(row[2]),
                    "utilization_percent": int(row[3]),
                    "temperature_c": int(row[4]),
                }
            )
        except ValueError:
            continue
    return rows


def build(manifest_path: Path, output_path: Path, samples: int, interval: float, max_util: int, max_delta_mib: int) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    output_path = output_path.resolve()
    manifest = read(manifest_path)
    selected = manifest.get("selection", {}).get("selected_ids", [])
    if (
        manifest.get("status") != "FROZEN_BEFORE_ACTUAL_SELECTED_PAGE_RUNTIME"
        or manifest.get("selection", {}).get("holdout") is not False
        or manifest.get("selection", {}).get("selection_frozen_before_runtime_measurement") is not True
        or len(selected) != 8
        or len(set(selected)) != 8
    ):
        raise ValueError("selected-8 manifest is not frozen under the expected development-only contract")
    executable = shutil.which("nvidia-smi")
    observations: list[dict[str, Any]] = []
    for index in range(max(1, samples)):
        observations.append({"sample": index + 1, "gpu": gpu_sample(executable)})
        if index + 1 < samples:
            time.sleep(max(0.0, interval))
    all_rows = [gpu for observation in observations for gpu in observation["gpu"]]
    by_index: dict[int, list[dict[str, Any]]] = {}
    for row in all_rows:
        by_index.setdefault(int(row["index"]), []).append(row)
    summaries = []
    for index, rows in sorted(by_index.items()):
        first = rows[0]
        peak_delta = max(int(row["memory_used_mib"]) - int(first["memory_used_mib"]) for row in rows)
        summaries.append(
            {
                "index": index,
                "name": first["name"],
                "baseline_memory_used_mib": first["memory_used_mib"],
                "peak_memory_used_mib": max(row["memory_used_mib"] for row in rows),
                "peak_memory_delta_mib": peak_delta,
                "peak_utilization_percent": max(row["utilization_percent"] for row in rows),
                "peak_temperature_c": max(row["temperature_c"] for row in rows),
            }
        )
    blockers: list[str] = []
    if not executable or not summaries:
        blockers.append("NVIDIA_SMI_UNAVAILABLE")
    for summary in summaries:
        if summary["peak_utilization_percent"] > max_util:
            blockers.append(f"GPU{summary['index']}_UTILIZATION>{max_util}%")
        if summary["peak_memory_delta_mib"] > max_delta_mib:
            blockers.append(f"GPU{summary['index']}_MEMORY_DELTA>{max_delta_mib}MiB")
    status = "READY_FOR_CLEAN_SELECTED8_RUNTIME" if not blockers else "BLOCKED_SHARED_GPU_LOAD"
    report = {
        "schema_version": "falconest-selected8-runtime-gate-1.0",
        "status": status,
        "created_at": datetime.now(UTC).isoformat(),
        "manifest": str(manifest_path),
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "selected_count": len(selected),
        "selected_ids": selected,
        "preflight": {
            "samples": observations,
            "gpu_summary": summaries,
            "max_allowed_peak_utilization_percent": max_util,
            "max_allowed_peak_memory_delta_mib": max_delta_mib,
            "timing_authoritative": not blockers,
            "conversion_started": False,
        },
        "blockers": blockers,
        "claim_boundary": (
            "This is a preflight gate only. A BLOCKED result contains no runtime or quality score; "
            "the selected-8 conversion must be started only after the same frozen manifest passes "
            "the low-interference GPU gate."
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--max-util", type=int, default=10)
    parser.add_argument("--max-memory-delta-mib", type=int, default=1000)
    args = parser.parse_args()
    report = build(args.manifest, args.output, args.samples, args.interval, args.max_util, args.max_memory_delta_mib)
    print(json.dumps({"status": report["status"], "blockers": report["blockers"], "conversion_started": False}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
