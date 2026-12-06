#!/usr/bin/env python3
"""Collect fixed PaddleOCR-VL outputs through an OpenAI-compatible endpoint.

The script has only standard-library dependencies so it can run inside the
serving container when Docker Desktop does not publish the configured port.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MODEL = "PaddlePaddle/PaddleOCR-VL-1.6"
MODEL_REVISION = "66317acc4c9fc17bd154591ce650735cd2855f3e"
OCR_PROMPT = "OCR:"
CHART_PROMPT = "Chart Recognition:"
CHART_ITEM_ID = "image-magazine_TheEconomist.2024.03.02_page_028-11"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_inputs(
    manifest: dict[str, Any], image_root: Path, expected_count: int = 5
) -> list[dict[str, Any]]:
    selected = []
    for item in manifest.get("items", []):
        if item.get("axis") != "image_semantics":
            continue
        visual = item["visual"]
        image_path = image_root / Path(visual["path"]).name
        if not image_path.is_file():
            raise FileNotFoundError(image_path)
        actual_sha = sha256_file(image_path)
        if actual_sha != visual["sha256"]:
            raise ValueError(f"image SHA-256 mismatch: {item['id']}")
        selected.append(
            {
                "id": item["id"],
                "page_id": item["page_id"],
                "image_path": str(image_path),
                "image_sha256": actual_sha,
                "attributes": item.get("attributes", {}),
            }
        )
    if len(selected) != expected_count:
        raise ValueError(
            f"expected exactly {expected_count} image_semantics items, got {len(selected)}"
        )
    return selected


def get_json(url: str, timeout: int = 10) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def infer(endpoint: str, image_path: Path, prompt: str) -> tuple[dict[str, Any], float]:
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
        "max_tokens": 2048,
        "temperature": 0,
    }
    request = urllib.request.Request(
        f"{endpoint.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=180) as response:
        result = json.loads(response.read().decode("utf-8"))
    return result, time.perf_counter() - started


def run(args: argparse.Namespace) -> dict[str, Any]:
    manifest_path = args.manifest.resolve()
    image_root = args.image_root.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inputs = select_inputs(manifest, image_root, args.expected_count)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if args.dry_run else "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
        "experiment": f"paddleocr-vl-picture-regions-fixed{len(inputs)}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "Fixed-input OCR/chart output collection only. Nonempty output and runtime are not "
            "accuracy; promotion requires two-reviewer region Gold."
        ),
        "selection_leakage_guard": (
            "Only id, page_id, image basename/hash, and attributes are loaded; "
            "reference_candidate and reviewer drafts are excluded."
        ),
        "model": {
            "repository": MODEL,
            "revision": MODEL_REVISION,
            "server": "vLLM 0.12.0 candidate",
            "endpoint": args.endpoint,
            "execution_transport": "container-local OpenAI-compatible HTTP",
            "trust_remote_code": True,
            "container_image": "falconest/paddleocr-vllm:0.12.0-candidate",
        },
        "generation": {
            "ocr_prompt": OCR_PROMPT,
            "chart_prompt": CHART_PROMPT,
            "chart_item_id": CHART_ITEM_ID,
            "max_tokens": 2048,
            "temperature": 0,
        },
        "gold_dependency": {
            "manifest": str(manifest_path),
            "human_verified": False,
            "required_independent_reviewers": 2,
        },
        "input_count": len(inputs),
        "inputs": inputs,
        "results": [],
    }
    if args.dry_run:
        return report

    models = get_json(f"{args.endpoint.rstrip('/')}/models")
    served_models = [item.get("id") for item in models.get("data", [])]
    if MODEL not in served_models:
        raise RuntimeError(f"expected served model {MODEL}, got {served_models}")
    report["runtime"] = {"served_models": served_models}
    experiment_started = time.perf_counter()
    for item in inputs:
        prompts = [OCR_PROMPT]
        if item["id"] == CHART_ITEM_ID:
            prompts.append(CHART_PROMPT)
        item_result = {
            "id": item["id"],
            "page_id": item["page_id"],
            "image_sha256": item["image_sha256"],
            "tasks": [],
        }
        for prompt in prompts:
            response, elapsed = infer(
                args.endpoint, Path(item["image_path"]), prompt
            )
            choices = response.get("choices", [])
            text = ""
            if choices:
                text = str(choices[0].get("message", {}).get("content") or "")
            item_result["tasks"].append(
                {
                    "prompt": prompt,
                    "elapsed_seconds": round(elapsed, 6),
                    "text": text,
                    "response": response,
                }
            )
        report["results"].append(item_result)
    report["runtime"]["experiment_seconds"] = round(
        time.perf_counter() - experiment_started, 6
    )
    task_results = [
        task for item in report["results"] for task in item["tasks"]
    ]
    report["runtime"]["task_count"] = len(task_results)
    report["output_health"] = {
        "task_outputs": len(task_results),
        "nonempty_outputs": sum(bool(task["text"].strip()) for task in task_results),
        "unicode_replacement_characters": sum(
            task["text"].count("\ufffd") for task in task_results
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--image-root", type=Path, required=True)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8118/v1")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--expected-count", type=int, default=5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = run(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(args.output), "status": report["status"], "results": len(report["results"])}))


if __name__ == "__main__":
    main()
