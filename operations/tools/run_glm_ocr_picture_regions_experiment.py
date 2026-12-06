#!/usr/bin/env python3
"""Collect fixed GLM-OCR text-recognition outputs for five picture regions.

The run excludes reference captions and reviewer drafts and remains non-scoring
until the independent region Gold is compiled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.util import MODELS_ROOT


MODEL_REVISION = "ca5d8b3e287e52589e37c28385d9655ee4372f9d"
MODEL_SHA256 = "a16eb0de98d199293371c560f95f83130d2a2c9612449df16839f08ff9498815"
PROMPT = "Text Recognition:"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_inputs(
    manifest: dict[str, Any], root: Path, expected_count: int = 5
) -> list[dict[str, Any]]:
    selected = []
    for item in manifest.get("items", []):
        if item.get("axis") != "image_semantics":
            continue
        image_path = root / item["visual"]["path"]
        actual_sha = sha256_file(image_path)
        if actual_sha != item["visual"]["sha256"]:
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


def run(args: argparse.Namespace) -> dict[str, Any]:
    root = args.root.resolve()
    manifest_path = (root / args.manifest).resolve()
    model_path = (root / args.model).resolve()
    inputs = select_inputs(
        json.loads(manifest_path.read_text(encoding="utf-8")),
        root,
        args.expected_count,
    )
    weights = model_path / "model.safetensors"
    if sha256_file(weights) != MODEL_SHA256:
        raise ValueError("GLM-OCR model.safetensors SHA-256 mismatch")

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if args.dry_run else "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
        "experiment": f"glm-ocr-picture-regions-text-recognition-fixed{len(inputs)}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "This is fixed-input OCR output collection, not image-description evaluation or "
            "an accuracy score. Promotion requires two-reviewer region Gold."
        ),
        "selection_leakage_guard": (
            "Only id, page_id, image path/hash, and attributes are loaded; "
            "reference_candidate and reviewer drafts are excluded."
        ),
        "model": {
            "repository": "zai-org/GLM-OCR",
            "revision": MODEL_REVISION,
            "path": str(model_path),
            "weights": "model.safetensors",
            "weights_sha256": MODEL_SHA256,
            "trust_remote_code": False,
            "dtype": "auto (model config bfloat16)",
        },
        "generation": {
            "prompt": PROMPT,
            "max_new_tokens": 2048,
            "do_sample": False,
        },
        "gold_dependency": {
            "manifest": str(manifest_path),
            "human_verified": False,
            "required_independent_reviewers": 2,
        },
        "input_count": len(inputs),
        "inputs": inputs,
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "results": [],
    }
    if args.dry_run:
        return report

    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for this fixed experiment")
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(model_path, local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        model_path,
        local_files_only=True,
        dtype="auto",
        device_map="cuda",
    ).eval()
    torch.cuda.synchronize()
    report["runtime"].update(
        {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "cuda_device": torch.cuda.get_device_name(0),
            "model_load_seconds": round(time.perf_counter() - load_started, 6),
            "model_gpu_allocated_mib": round(torch.cuda.memory_allocated() / 1048576, 3),
        }
    )

    experiment_started = time.perf_counter()
    for item in inputs:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "url": item["image_path"]},
                    {"type": "text", "text": PROMPT},
                ],
            }
        ]
        model_inputs = processor.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=True,
            return_dict=True,
            return_tensors="pt",
        ).to(model.device)
        model_inputs.pop("token_type_ids", None)
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        started = time.perf_counter()
        with torch.inference_mode():
            generated_ids = model.generate(
                **model_inputs,
                max_new_tokens=2048,
                do_sample=False,
            )
        torch.cuda.synchronize()
        continuation = generated_ids[0][model_inputs["input_ids"].shape[1] :]
        report["results"].append(
            {
                "id": item["id"],
                "page_id": item["page_id"],
                "image_sha256": item["image_sha256"],
                "elapsed_seconds": round(time.perf_counter() - started, 6),
                "generated_tokens": int(continuation.shape[-1]),
                "peak_gpu_allocated_mib": round(
                    torch.cuda.max_memory_allocated() / 1048576, 3
                ),
                "raw_text": processor.decode(
                    continuation, skip_special_tokens=False
                ),
                "text": processor.decode(continuation, skip_special_tokens=True),
            }
        )
    report["runtime"]["experiment_seconds"] = round(
        time.perf_counter() - experiment_started, 6
    )
    report["output_health"] = {
        "outputs": len(report["results"]),
        "nonempty_outputs": sum(
            bool(item["text"].strip()) for item in report["results"]
        ),
        "unicode_replacement_characters": sum(
            item["text"].count("\ufffd") for item in report["results"]
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"),
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=MODELS_ROOT / f"glm-ocr/{MODEL_REVISION}",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("benchmarks/reports/glm-ocr-picture-regions-text-fixed5-20260803.json"),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--expected-count", type=int, default=5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = run(args)
    output = args.output if args.output.is_absolute() else args.root / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(output), "status": report["status"], "results": len(report["results"])}))


if __name__ == "__main__":
    main()
