from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _system_memory() -> tuple[int, int] | None:
    """Return total and used physical memory without optional dependencies."""
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                ("total_phys", ctypes.c_ulonglong),
                ("avail_phys", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong),
                ("avail_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong),
                ("avail_extended_virtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.total_phys), int(status.total_phys - status.avail_phys)
    if Path("/proc/meminfo").is_file():
        values: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, raw = line.split(":", 1)
            values[key] = int(raw.strip().split()[0]) * 1024
        total = values.get("MemTotal")
        available = values.get("MemAvailable")
        if total is not None and available is not None:
            return total, total - available
    return None


def _parse_nvidia_csv(text: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, line in enumerate(text.splitlines()):
        values = [item.strip() for item in line.split(",")]
        if len(values) != 5:
            continue
        try:
            result.append(
                {
                    "index": index,
                    "name": values[0],
                    "memory_total_mib": int(values[1]),
                    "memory_used_mib": int(values[2]),
                    "gpu_utilization_percent": int(values[3]),
                    "temperature_c": int(values[4]),
                }
            )
        except ValueError:
            continue
    return result


def _gpu_sample(nvidia_smi: str | None) -> list[dict[str, Any]]:
    if not nvidia_smi:
        return []
    completed = subprocess.run(
        [
            nvidia_smi,
            "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=10,
    )
    return _parse_nvidia_csv(completed.stdout) if completed.returncode == 0 else []


def _directory_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _quality_snapshot(run_dir: Path) -> dict[str, Any]:
    run = _read_json(run_dir / "run.json")
    document = _read_json(run_dir / "document.json")
    validation = _read_json(run_dir / "validation" / "report.json")
    blocks = [item for item in document.get("blocks", []) if isinstance(item, dict)]
    html = (run_dir / "document.html").read_text(encoding="utf-8", errors="strict")
    coverage = [
        item.get("coverage_supplement")
        for item in blocks
        if isinstance(item.get("coverage_supplement"), dict)
    ]
    return {
        "run_status": run.get("status"),
        "adapter_seconds": run.get("elapsed_seconds"),
        "pages": document.get("source", {}).get("page_count"),
        "represented_pages": len(
            {int(item["page"]) for item in blocks if isinstance(item.get("page"), int)}
        ),
        "blocks": len(blocks),
        "facsimile_pages": len(document.get("facsimile", {}).get("pages", [])),
        "formula_specialist": document.get("formula_specialist", {}),
        "formula_structural_failures": validation.get("metrics", {}).get(
            "formula_structural_failures"
        ),
        "katex_failures": validation.get("metrics", {}).get("katex_failures"),
        "semantic_critical": validation.get("semantic_risk_probe", {}).get(
            "critical_count"
        ),
        "semantic_warnings": validation.get("semantic_risk_probe", {}).get(
            "warning_count"
        ),
        "undecodable_glyphs": sum(
            int(item.get("undecodable_glyphs") or 0) for item in coverage
        ),
        "glyphs_referenced_to_formula_specialist": sum(
            int(item.get("glyphs_referenced_to_formula_specialist") or 0)
            for item in coverage
        ),
        "unicode_replacement_characters": html.count("\ufffd"),
        "validation": validation.get("summary", {}),
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    source = args.source.resolve()
    output_root = args.output_root.resolve()
    run_dir = output_root / args.run_id
    report_path = args.report.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if run_dir.exists():
        raise FileExistsError(f"Refusing to overwrite run: {run_dir}")
    if report_path.exists():
        raise FileExistsError(f"Refusing to overwrite report: {report_path}")
    nvidia_smi = shutil.which("nvidia-smi")
    baseline_memory = _system_memory()
    baseline_gpu = _gpu_sample(nvidia_smi)
    command = [
        sys.executable,
        "-m",
        "pipeline.cli",
        "convert",
        "--framework",
        args.framework,
        "--version",
        args.version,
        "--mode",
        args.mode,
        "--input",
        str(source),
        "--output-root",
        str(output_root),
        "--run-id",
        args.run_id,
    ]
    if args.image_candidate_bundle:
        command.extend(
            ["--image-candidate-bundle", str(args.image_candidate_bundle.resolve())]
        )
    log_root = output_root / "_resource-profile-logs"
    log_root.mkdir(parents=True, exist_ok=True)
    stdout_path = log_root / f"{args.run_id}.stdout.log"
    stderr_path = log_root / f"{args.run_id}.stderr.log"
    samples: list[dict[str, Any]] = []
    started_at = datetime.now(UTC)
    started = time.perf_counter()
    stop = threading.Event()

    def monitor() -> None:
        while not stop.is_set():
            memory = _system_memory()
            samples.append(
                {
                    "elapsed_seconds": round(time.perf_counter() - started, 3),
                    "system_memory_used_bytes": memory[1] if memory else None,
                    "gpu": _gpu_sample(nvidia_smi),
                    "run_directory_bytes": _directory_bytes(run_dir),
                }
            )
            stop.wait(args.interval)

    with stdout_path.open("w", encoding="utf-8", newline="\n") as stdout, stderr_path.open(
        "w", encoding="utf-8", newline="\n"
    ) as stderr:
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            stdout=stdout,
            stderr=stderr,
            text=True,
            encoding="utf-8",
            errors="strict",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        try:
            return_code = process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
            return_code = 124
        finally:
            stop.set()
            thread.join(timeout=max(2.0, args.interval + 1.0))
    finished = time.perf_counter()
    final_memory = _system_memory()
    final_gpu = _gpu_sample(nvidia_smi)
    if not samples:
        samples.append(
            {
                "elapsed_seconds": round(finished - started, 3),
                "system_memory_used_bytes": final_memory[1] if final_memory else None,
                "gpu": final_gpu,
                "run_directory_bytes": _directory_bytes(run_dir),
            }
        )
    memory_values = [
        int(item["system_memory_used_bytes"])
        for item in samples
        if isinstance(item.get("system_memory_used_bytes"), int)
    ]
    disk_values = [int(item["run_directory_bytes"]) for item in samples]
    gpu_by_index: dict[int, list[dict[str, Any]]] = {}
    for sample in samples:
        for gpu in sample.get("gpu", []):
            gpu_by_index.setdefault(int(gpu["index"]), []).append(gpu)
    gpu_summary = []
    for index, values in sorted(gpu_by_index.items()):
        baseline = next(
            (item for item in baseline_gpu if int(item["index"]) == index), None
        )
        peak_memory = max(int(item["memory_used_mib"]) for item in values)
        gpu_summary.append(
            {
                "index": index,
                "name": values[0]["name"],
                "memory_total_mib": values[0]["memory_total_mib"],
                "baseline_memory_used_mib": (
                    baseline["memory_used_mib"] if baseline else None
                ),
                "peak_memory_used_mib": peak_memory,
                "peak_memory_delta_mib": (
                    peak_memory - int(baseline["memory_used_mib"])
                    if baseline
                    else None
                ),
                "peak_utilization_percent": max(
                    int(item["gpu_utilization_percent"]) for item in values
                ),
                "peak_temperature_c": max(int(item["temperature_c"]) for item in values),
            }
        )
    baseline_used = baseline_memory[1] if baseline_memory else None
    peak_used = max(memory_values) if memory_values else None
    report = {
        "schema_version": "pdf-conversion-resource-profile-v1",
        "status": (
            "COMPLETED" if return_code == 0 and (run_dir / "document.json").is_file() else "FAILED"
        ),
        "created_at": datetime.now(UTC).isoformat(),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "input": str(source),
        "framework": args.framework,
        "image_candidate_bundle": (
            str(args.image_candidate_bundle.resolve())
            if args.image_candidate_bundle
            else None
        ),
        "output_run": str(run_dir),
        "command": command,
        "sampling": {
            "interval_seconds": args.interval,
            "samples": len(samples),
            "scope": (
                "System-wide physical RAM and whole-GPU metrics include shared services; "
                "baseline deltas are not process-exclusive attribution."
            ),
        },
        "runtime": {
            "started_at": started_at.isoformat(),
            "wall_seconds": finished - started,
            "timeout_seconds": args.timeout,
            "return_code": return_code,
            "within_1800_seconds": finished - started < 1800,
        },
        "memory": {
            "total_physical_bytes": baseline_memory[0] if baseline_memory else None,
            "baseline_used_bytes": baseline_used,
            "peak_used_bytes": peak_used,
            "peak_delta_bytes": (
                peak_used - baseline_used
                if peak_used is not None and baseline_used is not None
                else None
            ),
            "final_used_bytes": final_memory[1] if final_memory else None,
        },
        "gpu": gpu_summary,
        "disk": {
            "peak_run_directory_bytes": max(disk_values, default=0),
            "final_run_directory_bytes": _directory_bytes(run_dir),
        },
        "logs": {"stdout": str(stdout_path), "stderr": str(stderr_path)},
        "quality": _quality_snapshot(run_dir) if return_code == 0 else None,
        "claim_boundary": (
            "This profile proves observed resource fit on one Windows development run. "
            "It is not a process-exclusive memory attribution, cold-service benchmark, "
            "cross-platform result, or semantic-accuracy score."
        ),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--framework", default="resilient-local-pdf")
    parser.add_argument("--version", default="1.2.0")
    parser.add_argument("--mode", default="semantic-first-formula-specialist")
    parser.add_argument(
        "--image-candidate-bundle",
        type=Path,
        help="Attach exact-match image candidates as review-only evidence.",
    )
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=1800.0)
    args = parser.parse_args()
    report = run(args)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
