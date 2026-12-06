#!/usr/bin/env python3
"""Run a fixed, non-scoring Florence-2 experiment on image-semantics regions.

This deliberately does not read reference captions or reviewer drafts.  The
result is exploratory until two independent human reviews have been compiled
into score-eligible region Gold.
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


MODEL_REVISION = "7c0fd5647b7d9dc0670820f053197167946cc26f"
MODEL_SHA256 = "8b4e610c952eef90a836c56cda0f398a672a3a6ca7b4d96b0e09a86dee42e2c3"
MODEL_CODE_SHA256 = "9fd1b4659a6623a075750bf18d8df3dd906ab186f4c4a110411d6c380a9a5617"
TASKS = ("<MORE_DETAILED_CAPTION>", "<OCR>", "<DENSE_REGION_CAPTION>")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_inputs(
    manifest: dict[str, Any], root: Path, expected_count: int = 5
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for item in manifest.get("items", []):
        if item.get("axis") != "image_semantics":
            continue
        visual = item["visual"]
        image_path = root / visual["path"]
        if not image_path.is_file():
            raise FileNotFoundError(image_path)
        actual_sha = sha256_file(image_path)
        if actual_sha != visual["sha256"]:
            raise ValueError(f"image SHA-256 mismatch: {item['id']}")
        # Do not copy reference_candidate into the run plan or model context.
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


def build_report_header(
    *, manifest_path: Path, model_path: Path, inputs: list[dict[str, Any]], dry_run: bool
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": "DRY_RUN" if dry_run else "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
        "experiment": f"florence-2-picture-semantics-fixed{len(inputs)}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "Exploratory runtime/output evidence only. This report is not an accuracy score, "
            "does not prove image-semantic quality, and cannot promote a routing policy before "
            "two-reviewer Gold consensus."
        ),
        "selection_leakage_guard": (
            "Only id, page_id, image path/hash, and attributes are loaded; "
            "reference_candidate and reviewer drafts are excluded."
        ),
        "gold_dependency": {
            "manifest": str(manifest_path),
            "human_verified": False,
            "required_independent_reviewers": 2,
        },
        "model": {
            "repository": "microsoft/Florence-2-large-ft",
            "revision": MODEL_REVISION,
            "path": str(model_path),
            "weights": "model.safetensors",
            "weights_sha256": MODEL_SHA256,
            "modeling_code_sha256": MODEL_CODE_SHA256,
            "upstream_status": "UNMERGED_HUGGINGFACE_PR_42_KV_CACHE_FIX",
            "trust_remote_code": True,
            "attn_implementation": "eager",
            "dtype": "float16",
        },
        "generation": {
            "tasks": list(TASKS),
            "max_new_tokens": 512,
            "num_beams": 3,
            "do_sample": False,
        },
        "input_count": len(inputs),
        "inputs": inputs,
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "results": [],
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    root = args.root.resolve()
    manifest_path = (root / args.manifest).resolve()
    model_path = (root / args.model).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inputs = select_inputs(manifest, root, args.expected_count)
    report = build_report_header(
        manifest_path=manifest_path, model_path=model_path, inputs=inputs, dry_run=args.dry_run
    )
    use_cuda = args.device == "cuda"
    report["runtime"].update(
        {
            "requested_device": args.device,
            "cpu_threads": args.cpu_threads if not use_cuda else None,
        }
    )
    report["model"]["dtype"] = "float16" if use_cuda else "float32"
    report["generation"]["max_new_tokens"] = args.max_new_tokens
    report["generation"]["num_beams"] = args.num_beams

    weights_path = model_path / "model.safetensors"
    if not weights_path.is_file():
        raise FileNotFoundError(weights_path)
    if sha256_file(weights_path) != MODEL_SHA256:
        raise ValueError("Florence-2 model.safetensors SHA-256 mismatch")
    if sha256_file(model_path / "modeling_florence2.py") != MODEL_CODE_SHA256:
        raise ValueError("Florence-2 modeling_florence2.py SHA-256 mismatch")
    if args.dry_run:
        return report

    import torch
    import timm
    import transformers
    from PIL import Image
    from transformers import AutoModelForCausalLM, AutoProcessor

    if use_cuda and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable")
    if not use_cuda:
        torch.set_num_threads(max(1, int(args.cpu_threads)))
    device = "cuda" if use_cuda else "cpu"
    dtype = torch.float16 if use_cuda else torch.float32
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(
        model_path, trust_remote_code=True, local_files_only=True
    )
    model_kwargs = {
        "trust_remote_code": True,
        "local_files_only": True,
        "dtype": dtype,
        "attn_implementation": "eager",
        "low_cpu_mem_usage": True,
    }
    if use_cuda:
        model_kwargs["device_map"] = "cuda"
    model = AutoModelForCausalLM.from_pretrained(model_path, **model_kwargs)
    if not use_cuda:
        model = model.to(device)
    model = model.eval()
    if use_cuda:
        torch.cuda.synchronize()
    report["runtime"].update(
        {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "timm": timm.__version__,
            "device": device,
            "model_load_seconds": round(time.perf_counter() - load_started, 6),
            "model_gpu_allocated_mib": (
                round(torch.cuda.memory_allocated() / 1048576, 3) if use_cuda else 0.0
            ),
        }
    )
    if use_cuda:
        report["runtime"]["cuda_device"] = torch.cuda.get_device_name(0)

    experiment_started = time.perf_counter()
    for item in inputs:
        with Image.open(item["image_path"]) as source:
            image = source.convert("RGB")
        item_result: dict[str, Any] = {
            "id": item["id"],
            "page_id": item["page_id"],
            "image_sha256": item["image_sha256"],
            "image_size": [image.width, image.height],
            "tasks": [],
        }
        for task in TASKS:
            if use_cuda:
                torch.cuda.reset_peak_memory_stats()
            encoded = processor(text=task, images=image, return_tensors="pt")
            inputs_tensor = {
                key: (
                    value.to(device, dtype=dtype)
                    if use_cuda and key == "pixel_values"
                    else value.to(device)
                    if hasattr(value, "to")
                    else value
                )
                for key, value in encoded.items()
            }
            if use_cuda:
                torch.cuda.synchronize()
            started = time.perf_counter()
            with torch.inference_mode():
                generated_ids = model.generate(
                    input_ids=inputs_tensor["input_ids"],
                    pixel_values=inputs_tensor["pixel_values"],
                    max_new_tokens=args.max_new_tokens,
                    do_sample=False,
                    num_beams=args.num_beams,
                )
            if use_cuda:
                torch.cuda.synchronize()
            elapsed = time.perf_counter() - started
            raw_text = processor.batch_decode(generated_ids, skip_special_tokens=False)[0]
            parsed = processor.post_process_generation(
                raw_text, task=task, image_size=(image.width, image.height)
            )
            item_result["tasks"].append(
                {
                    "task": task,
                    "elapsed_seconds": round(elapsed, 6),
                    "generated_tokens": int(generated_ids.shape[-1]),
                    "peak_gpu_allocated_mib": (
                        round(torch.cuda.max_memory_allocated() / 1048576, 3)
                        if use_cuda
                        else 0.0
                    ),
                    "raw_text": raw_text,
                    "parsed": json_safe(parsed),
                }
            )
        report["results"].append(item_result)

    report["runtime"]["experiment_seconds"] = round(
        time.perf_counter() - experiment_started, 6
    )
    report["runtime"]["task_count"] = len(inputs) * len(TASKS)
    report["runtime"]["seconds_per_100_images"] = round(
        report["runtime"]["experiment_seconds"] / max(len(inputs), 1) * 100.0, 6
    )
    task_results = [
        task_result
        for item_result in report["results"]
        for task_result in item_result["tasks"]
    ]
    dense_results = [
        task_result
        for task_result in task_results
        if task_result["task"] == "<DENSE_REGION_CAPTION>"
    ]
    report["output_health"] = {
        "task_outputs": len(task_results),
        "nonempty_raw_outputs": sum(
            bool(task_result["raw_text"].strip()) for task_result in task_results
        ),
        "unicode_replacement_characters": sum(
            task_result["raw_text"].count("\ufffd") for task_result in task_results
        ),
        "dense_region_items": len(dense_results),
        "dense_region_nonempty_items": sum(
            bool(
                task_result.get("parsed", {})
                .get("<DENSE_REGION_CAPTION>", {})
                .get("bboxes", [])
            )
            for task_result in dense_results
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"),
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=MODELS_ROOT / f"florence-2/{MODEL_REVISION}",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("benchmarks/reports/florence-2-picture-semantics-fixed5-20260803.json"),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--expected-count", type=int, default=5)
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--max-new-tokens", type=int, default=512)
    parser.add_argument("--num-beams", type=int, default=3)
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
