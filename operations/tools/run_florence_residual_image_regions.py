#!/usr/bin/env python3
"""Generate review-only local captions/OCR for post-normalization image residuals."""

from __future__ import annotations

import argparse
import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.util import MODELS_ROOT, sha256_file


MODEL_REVISION = "7c0fd5647b7d9dc0670820f053197167946cc26f"
MODEL_SHA256 = "8b4e610c952eef90a836c56cda0f398a672a3a6ca7b4d96b0e09a86dee42e2c3"
MODEL_CODE_SHA256 = "9fd1b4659a6623a075750bf18d8df3dd906ab186f4c4a110411d6c380a9a5617"
TASKS = ("<MORE_DETAILED_CAPTION>", "<OCR>")


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def select_inputs(manifest: dict[str, Any], manifest_path: Path) -> list[dict[str, Any]]:
    crop_root = manifest_path.parent / "crops"
    selected: list[dict[str, Any]] = []
    for item in manifest.get("rendered_regions", []):
        if not isinstance(item, dict) or item.get("role") != "residual-image-semantics":
            continue
        image_path = (crop_root / str(item.get("asset") or "")).resolve()
        if not image_path.is_file() or crop_root.resolve() not in image_path.parents:
            raise FileNotFoundError(image_path)
        digest = sha256_file(image_path)
        if digest != item.get("sha256"):
            raise ValueError(f"crop SHA-256 mismatch: {item.get('job_id')}")
        selected.append(
            {
                "job_id": item.get("job_id"),
                "block_id": item.get("block_id"),
                "page": item.get("page"),
                "bbox_pdf": item.get("bbox_pdf"),
                "image_path": str(image_path),
                "image_sha256": digest,
            }
        )
    if not selected:
        raise ValueError("No residual-image-semantics crops were selected")
    return selected


def run(args: argparse.Namespace) -> dict[str, Any]:
    manifest_path = args.crop_manifest.resolve()
    model_path = args.model.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inputs = select_inputs(manifest, manifest_path)
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "DRY_RUN" if args.dry_run else "DIAGNOSTIC_CANDIDATES_NOT_SELECTED",
        "experiment": "florence-2-post-normalization-image-residuals",
        "created_at": datetime.now(UTC).isoformat(),
        "score_eligible": False,
        "holdout": False,
        "promoted": False,
        "automatic_replacement_performed": False,
        "crop_manifest": str(manifest_path),
        "crop_manifest_sha256": sha256_file(manifest_path),
        "selection_policy": "post-normalization placeholder-image-description only",
        "model": {
            "repository": "microsoft/Florence-2-large-ft",
            "revision": MODEL_REVISION,
            "path": str(model_path),
            "weights_sha256": MODEL_SHA256,
            "modeling_code_sha256": MODEL_CODE_SHA256,
            "upstream_status": "UNMERGED_HUGGINGFACE_PR_42_KV_CACHE_FIX",
            "dtype": "float16",
            "attention": "eager",
        },
        "generation": {
            "tasks": list(TASKS),
            "max_new_tokens": 384,
            "num_beams": 3,
            "do_sample": False,
        },
        "input_count": len(inputs),
        "inputs": inputs,
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "results": [],
        "claim_boundary": (
            "Florence outputs are independent local review candidates. Prior diagnostics "
            "found material caption errors, so no candidate is written into rich text until "
            "a stronger agreement or human-Gold gate authorizes the exact field."
        ),
    }
    weights = model_path / "model.safetensors"
    if sha256_file(weights) != MODEL_SHA256:
        raise ValueError("Florence-2 model.safetensors SHA-256 mismatch")
    if sha256_file(model_path / "modeling_florence2.py") != MODEL_CODE_SHA256:
        raise ValueError("Florence-2 modeling_florence2.py SHA-256 mismatch")
    if args.dry_run:
        return report

    import timm
    import torch
    import transformers
    from PIL import Image
    from transformers import AutoModelForCausalLM, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for this pinned local experiment")
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(
        model_path, trust_remote_code=True, local_files_only=True
    )
    model = AutoModelForCausalLM.from_pretrained(
        model_path,
        trust_remote_code=True,
        local_files_only=True,
        dtype=torch.float16,
        attn_implementation="eager",
        low_cpu_mem_usage=True,
        device_map="cuda",
    ).eval()
    torch.cuda.synchronize()
    report["runtime"].update(
        {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "timm": timm.__version__,
            "cuda_device": torch.cuda.get_device_name(0),
            "model_load_seconds": round(time.perf_counter() - load_started, 6),
            "model_gpu_allocated_mib": round(torch.cuda.memory_allocated() / 1048576, 3),
        }
    )
    started_all = time.perf_counter()
    for item in inputs:
        with Image.open(item["image_path"]) as source:
            image = source.convert("RGB")
        result: dict[str, Any] = {
            "job_id": item["job_id"],
            "block_id": item["block_id"],
            "page": item["page"],
            "image_sha256": item["image_sha256"],
            "image_size": [image.width, image.height],
            "tasks": [],
        }
        for task in TASKS:
            torch.cuda.reset_peak_memory_stats()
            tensors = processor(text=task, images=image, return_tensors="pt").to(
                "cuda", torch.float16
            )
            torch.cuda.synchronize()
            task_started = time.perf_counter()
            with torch.inference_mode():
                generated = model.generate(
                    input_ids=tensors["input_ids"],
                    pixel_values=tensors["pixel_values"],
                    max_new_tokens=384,
                    do_sample=False,
                    num_beams=3,
                )
            torch.cuda.synchronize()
            raw = processor.batch_decode(generated, skip_special_tokens=False)[0]
            parsed = processor.post_process_generation(
                raw, task=task, image_size=(image.width, image.height)
            )
            result["tasks"].append(
                {
                    "task": task,
                    "elapsed_seconds": round(time.perf_counter() - task_started, 6),
                    "generated_tokens": int(generated.shape[-1]),
                    "peak_gpu_allocated_mib": round(
                        torch.cuda.max_memory_allocated() / 1048576, 3
                    ),
                    "raw_text": raw,
                    "parsed": json_safe(parsed),
                }
            )
        report["results"].append(result)
    report["runtime"]["experiment_seconds"] = round(time.perf_counter() - started_all, 6)
    task_outputs = [task for item in report["results"] for task in item["tasks"]]
    report["output_health"] = {
        "task_outputs": len(task_outputs),
        "nonempty_raw_outputs": sum(bool(item["raw_text"].strip()) for item in task_outputs),
        "unicode_replacement_characters": sum(item["raw_text"].count("\ufffd") for item in task_outputs),
        "quality_interpretation": "NONE_WITHOUT_ADJUDICATION",
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--crop-manifest", required=True, type=Path)
    parser.add_argument(
        "--model",
        type=Path,
        default=MODELS_ROOT / f"florence-2/{MODEL_REVISION}",
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    report = run(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "inputs": report["input_count"],
                "outputs": len(report["results"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
