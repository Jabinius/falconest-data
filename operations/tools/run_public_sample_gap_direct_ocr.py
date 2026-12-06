"""Run a strict, candidate-only direct-image OCR probe on the public gap.

The OmniDocBench gap pages are public page images wrapped into PDFs for the
object-layer probe.  This script deliberately bypasses that wrapper and sends
the original PNGs to a local OpenAI-compatible PaddleOCR-VL service.  It never
silently bypasses the shared-GPU gate and never marks the result score-eligible.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


MODEL = "PaddlePaddle/PaddleOCR-VL-1.6"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gpu_preflight(max_utilization: float) -> dict[str, Any]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return {
            "status": "UNAVAILABLE",
            "max_utilization_percent": max_utilization,
            "devices": [],
            "detail": "nvidia-smi is not available",
        }
    result = subprocess.run(
        [
            executable,
            "--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
        timeout=10,
    )
    devices: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        fields = [item.strip() for item in line.split(",")]
        if len(fields) != 5:
            continue
        try:
            devices.append(
                {
                    "index": int(fields[0]),
                    "utilization_percent": float(fields[1]),
                    "memory_used_mib": float(fields[2]),
                    "memory_total_mib": float(fields[3]),
                    "temperature_c": float(fields[4]),
                }
            )
        except ValueError:
            continue
    passed = bool(devices) and all(
        item["utilization_percent"] <= max_utilization for item in devices
    )
    return {
        "status": "PASS" if passed else "BLOCKED_SHARED_GPU_LOAD",
        "max_utilization_percent": max_utilization,
        "devices": devices,
        "detail": result.stderr.strip() or None,
    }


def load_inputs(acquired_report: Path, image_root: Path) -> list[dict[str, Any]]:
    report = json.loads(acquired_report.read_text(encoding="utf-8-sig"))
    records = report.get("records")
    if not isinstance(records, list) or len(records) != 23:
        raise ValueError("expected exactly 23 acquired gap records")
    inputs: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("invalid acquired record")
        filename = Path(str(record.get("image_filename") or "")).name
        if not filename:
            raise ValueError("missing image filename")
        path = (image_root / filename).resolve()
        if image_root.resolve() not in path.parents or not path.is_file():
            raise FileNotFoundError(path)
        actual_sha = sha256_file(path)
        if actual_sha != record.get("image_sha256"):
            raise ValueError(f"image SHA-256 mismatch: {filename}")
        inputs.append(
            {
                "id": filename,
                "axis": str(record.get("axis") or "unknown"),
                "path": str(path),
                "sha256": actual_sha,
                "width": record.get("width"),
                "height": record.get("height"),
            }
        )
    return inputs


def endpoint_models(endpoint: str, timeout: int) -> list[str]:
    request = urllib.request.Request(endpoint.rstrip("/") + "/models", method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        value = json.loads(response.read().decode("utf-8"))
    return [
        str(item.get("id"))
        for item in value.get("data", [])
        if isinstance(item, dict) and item.get("id")
    ]


def response_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(value or "")


def infer(endpoint: str, image_path: Path, prompt: str, timeout: int) -> dict[str, Any]:
    mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    data_url = f"data:{mime};base64,{base64.b64encode(image_path.read_bytes()).decode('ascii')}"
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 4096,
    }
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        value = json.loads(response.read().decode("utf-8"))
    choices = value.get("choices") if isinstance(value, dict) else []
    content = ""
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message") or {}
        if isinstance(message, dict):
            content = response_text(message.get("content"))
    return {
        "status": "COMPLETED" if content.strip() else "EMPTY",
        "elapsed_seconds": round(time.perf_counter() - started, 6),
        "content": content,
        "usage": value.get("usage", {}) if isinstance(value, dict) else {},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--acquired-report", type=Path, required=True)
    parser.add_argument("--image-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8118/v1")
    parser.add_argument("--prompt", default="OCR:")
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--max-gpu-utilization", type=float, default=10.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    inputs = load_inputs(args.acquired_report.resolve(), args.image_root.resolve())
    report: dict[str, Any] = {
        "schema_version": "falconest-public-sample-gap-direct-ocr-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "DRY_RUN" if args.dry_run else "PENDING",
        "framework": "paddleocr-vl",
        "version": "1.6",
        "model": MODEL,
        "input_modality": "direct_raster_image",
        "prompt": args.prompt,
        "endpoint": args.endpoint,
        "input_count": len(inputs),
        "inputs": inputs,
        "score_eligible": False,
        "gold_used": False,
        "holdout": False,
        "results": [],
        "claim_boundary": (
            "Direct-image OCR candidate-only diagnostic. It does not rank native-PDF "
            "extractors, does not use Gold, and cannot prove universal conversion accuracy."
        ),
    }
    if args.dry_run:
        report["status"] = "DRY_RUN"
    else:
        report["gpu_preflight"] = gpu_preflight(args.max_gpu_utilization)
        if report["gpu_preflight"]["status"] != "PASS":
            report["status"] = "BLOCKED_SHARED_GPU_LOAD"
            report["block_reason"] = report["gpu_preflight"]
        else:
            try:
                served_models = endpoint_models(args.endpoint, min(args.timeout, 30))
                report["served_models"] = served_models
                if MODEL not in served_models:
                    raise RuntimeError(f"expected {MODEL}, got {served_models}")
            except Exception as exc:
                report["status"] = "BLOCKED_OCR_SERVICE_UNAVAILABLE"
                report["block_reason"] = f"{type(exc).__name__}: {exc}"
            else:
                report["status"] = "RUNNING"
                started_all = time.perf_counter()
                for item in inputs:
                    try:
                        result = infer(
                            args.endpoint,
                            Path(item["path"]),
                            args.prompt,
                            args.timeout,
                        )
                    except Exception as exc:
                        result = {
                            "status": "FAILED",
                            "elapsed_seconds": None,
                            "content": "",
                            "usage": {},
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    report["results"].append(
                        {
                            "id": item["id"],
                            "axis": item["axis"],
                            "sha256": item["sha256"],
                            **result,
                        }
                    )
                report["elapsed_seconds"] = round(
                    time.perf_counter() - started_all, 6
                )
                report["status"] = (
                    "COMPLETED_CANDIDATE_ONLY"
                    if all(item["status"] == "COMPLETED" for item in report["results"])
                    else "COMPLETED_WITH_FAILURES"
                )
    results = report.get("results") or []
    report["output_health"] = {
        "pages_completed": sum(item.get("status") == "COMPLETED" for item in results),
        "pages_failed": sum(item.get("status") == "FAILED" for item in results),
        "pages_empty": sum(item.get("status") == "EMPTY" for item in results),
        "nonempty_pages": sum(bool(str(item.get("content") or "").strip()) for item in results),
        "replacement_characters": sum(
            str(item.get("content") or "").count("\ufffd") for item in results
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "pages": len(inputs),
                "output_health": report["output_health"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] in {"DRY_RUN", "COMPLETED_CANDIDATE_ONLY"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
