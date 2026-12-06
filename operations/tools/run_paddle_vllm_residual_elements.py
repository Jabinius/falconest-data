from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


MODEL = "PaddlePaddle/PaddleOCR-VL-1.6"
ROLE_TASKS = {
    "residual-formula": ["Formula Recognition:"],
    "residual-image-semantics": ["Chart Recognition:", "OCR:"],
    "residual-table-topology": ["Table Recognition:"],
}


def select_inputs(
    manifest: dict[str, Any], manifest_path: Path, selected_ids: set[str]
) -> list[dict[str, Any]]:
    crop_root = manifest_path.parent / "crops"
    inputs: list[dict[str, Any]] = []
    for item in manifest.get("rendered_regions", []):
        if not isinstance(item, dict) or item.get("role") not in ROLE_TASKS:
            continue
        job_id = str(item.get("job_id") or "")
        if selected_ids and job_id not in selected_ids:
            continue
        path = (crop_root / str(item.get("asset") or "")).resolve()
        if not path.is_file() or crop_root.resolve() not in path.parents:
            raise FileNotFoundError(path)
        inputs.append(
            {
                "job_id": job_id,
                "block_id": item.get("block_id"),
                "page": item.get("page"),
                "role": item.get("role"),
                "path": str(path),
                "sha256": item.get("sha256"),
            }
        )
    if selected_ids - {str(item["job_id"]) for item in inputs}:
        raise ValueError("Some selected job IDs are absent from the crop manifest")
    if not inputs:
        raise ValueError("No residual element inputs selected")
    return inputs


def request_body(image_bytes: bytes, prompt: str) -> dict[str, Any]:
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 1024,
    }


def post(endpoint: str, body: dict[str, Any], timeout: int) -> dict[str, Any]:
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        value = json.loads(response.read().decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Unexpected vLLM response")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--crop-manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--endpoint", default="http://paddle-vllm:8118/v1")
    parser.add_argument("--select", default="")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    manifest_path = args.crop_manifest.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected_ids = {item.strip() for item in args.select.split(",") if item.strip()}
    inputs = select_inputs(manifest, manifest_path, selected_ids)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if args.dry_run else "DIAGNOSTIC_CANDIDATES_NOT_SELECTED",
        "created_at": datetime.now(UTC).isoformat(),
        "framework": "paddleocr-vl",
        "version": "1.6",
        "model": MODEL,
        "mode": "isolated-vllm-residual-elements",
        "endpoint": args.endpoint,
        "input_count": len(inputs),
        "inputs": inputs,
        "gold_used": False,
        "holdout": False,
        "score_eligible": False,
        "automatic_replacement_performed": False,
        "results": [],
        "claim_boundary": (
            "Element outputs are independent review candidates. OCR/chart/formula syntax "
            "does not prove semantic equivalence and cannot automatically replace rich text."
        ),
    }
    started_all = time.perf_counter()
    if not args.dry_run:
        for item in inputs:
            image_bytes = Path(item["path"]).read_bytes()
            result = {key: item[key] for key in ("job_id", "block_id", "page", "role", "sha256")}
            result["tasks"] = []
            for prompt in ROLE_TASKS[str(item["role"])]:
                started = time.perf_counter()
                try:
                    response = post(
                        args.endpoint,
                        request_body(image_bytes, prompt),
                        args.timeout,
                    )
                    choices = response.get("choices", [])
                    content = ""
                    if choices and isinstance(choices[0], dict):
                        content = str(choices[0].get("message", {}).get("content") or "")
                    task = {
                        "prompt": prompt,
                        "status": "COMPLETED" if content.strip() else "EMPTY",
                        "elapsed_seconds": time.perf_counter() - started,
                        "content": content,
                        "usage": response.get("usage", {}),
                        "error": None,
                    }
                except Exception as exc:
                    task = {
                        "prompt": prompt,
                        "status": "FAILED",
                        "elapsed_seconds": time.perf_counter() - started,
                        "content": "",
                        "usage": {},
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                result["tasks"].append(task)
            report["results"].append(result)
    report["elapsed_seconds"] = time.perf_counter() - started_all
    tasks = [task for item in report["results"] for task in item["tasks"]]
    report["output_health"] = {
        "tasks": len(tasks),
        "completed": sum(task["status"] == "COMPLETED" for task in tasks),
        "failed": sum(task["status"] == "FAILED" for task in tasks),
        "empty": sum(task["status"] == "EMPTY" for task in tasks),
        "replacement_characters": sum(str(task["content"]).count("\ufffd") for task in tasks),
        "quality_interpretation": "NONE_WITHOUT_ADJUDICATION",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"status": report["status"], **report["output_health"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
