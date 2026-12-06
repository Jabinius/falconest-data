#!/usr/bin/env python3
"""Run pinned Infinity-Parser2-Flash on the fixed five picture regions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from operations.tools.run_infinity_olmocr_dev import (
    MODEL_REVISION,
    PROMPT_DOC2JSON,
    generate_page,
    json_to_markdown,
)


MODEL_ID = "infly/Infinity-Parser2-Flash"
WEIGHT_SHA256 = "761cb9295e05047bc8628effd7381023458f193955b804098dd332c464f26150"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def select_inputs(
    manifest: dict[str, Any], image_root: Path
) -> list[dict[str, Any]]:
    selected = []
    for item in manifest.get("items", []):
        if item.get("axis") != "image_semantics":
            continue
        visual = item["visual"]
        image_path = image_root / Path(visual["path"]).name
        if not image_path.is_file():
            raise FileNotFoundError(image_path)
        image_sha256 = sha256_file(image_path)
        if image_sha256 != visual["sha256"]:
            raise ValueError(f"image SHA-256 mismatch: {item['id']}")
        selected.append(
            {
                "id": item["id"],
                "page_id": item["page_id"],
                "image_path": str(image_path),
                "image_sha256": image_sha256,
                "attributes": item.get("attributes", {}),
            }
        )
    if len(selected) != 5:
        raise ValueError(f"expected exactly 5 image_semantics items, got {len(selected)}")
    return selected


def build_header(
    manifest_path: Path,
    model_dir: Path,
    inputs: list[dict[str, Any]],
    dry_run: bool,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": "DRY_RUN" if dry_run else "EXPERIMENTAL_AWAITING_HUMAN_GOLD",
        "experiment": "infinity-parser2-flash-picture-regions-doc2json-fixed5",
        "created_at": datetime.now(UTC).isoformat(),
        "score_eligible": False,
        "promoted": False,
        "holdout": False,
        "claim_boundary": (
            "Fixed-input document-layout/OCR candidate collection only. The official "
            "prompt explicitly leaves figure content empty; runtime, JSON validity, and "
            "nonempty output are not image-semantics accuracy."
        ),
        "selection_leakage_guard": (
            "Only id, page_id, image basename/hash, and attributes are loaded; "
            "reference_candidate and reviewer drafts are excluded."
        ),
        "model": {
            "repository": MODEL_ID,
            "revision": MODEL_REVISION,
            "weight_sha256": WEIGHT_SHA256,
            "path": str(model_dir),
            "trust_remote_code": False,
        },
        "generation": {
            "task": "doc2json",
            "prompt_sha256": hashlib.sha256(
                PROMPT_DOC2JSON.encode("utf-8")
            ).hexdigest(),
            "max_new_tokens": 4096,
            "min_pixels": 2048,
            "max_pixels": 8_388_608,
            "temperature": 0.0,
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


def has_nonempty_element_text(structured_text: str) -> bool:
    try:
        payload = json.loads(structured_text)
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, list):
        return False
    return any(
        isinstance(item, dict) and bool(str(item.get("text") or "").strip())
        for item in payload
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    manifest_path = args.manifest.resolve()
    image_root = args.image_root.resolve()
    model_dir = args.model_dir.resolve()
    overlay = args.overlay.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inputs = select_inputs(manifest, image_root)
    report = build_header(manifest_path, model_dir, inputs, args.dry_run)
    if args.dry_run:
        return report

    integrity = json.loads(
        (model_dir / "download-manifest.json").read_text(encoding="utf-8")
    )
    if (
        integrity.get("model_id") != MODEL_ID
        or integrity.get("revision") != MODEL_REVISION
        or integrity.get("integrity") != "verified"
        or integrity.get("weight", {}).get("sha256") != WEIGHT_SHA256
    ):
        raise RuntimeError("pinned Infinity model integrity manifest is invalid")
    if sha256_file(model_dir / "model.safetensors") != WEIGHT_SHA256:
        raise RuntimeError("Infinity model.safetensors SHA-256 mismatch")

    sys.path.insert(0, str(overlay))
    import torch
    from PIL import Image
    from qwen_vl_utils import process_vision_info
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for the Infinity fixed-five experiment")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(model_dir, local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        model_dir,
        dtype=torch.float16,
        device_map="auto",
        local_files_only=True,
    )
    model.eval()
    load_seconds = time.perf_counter() - load_started
    torch.cuda.reset_peak_memory_stats()

    experiment_started = time.perf_counter()
    for item in inputs:
        image = Image.open(item["image_path"]).convert("RGB")
        item_started = time.perf_counter()
        raw_text, input_tokens, output_tokens = generate_page(
            image=image,
            prompt=PROMPT_DOC2JSON,
            processor=processor,
            model=model,
            torch=torch,
            process_vision_info=process_vision_info,
            max_new_tokens=4096,
            min_pixels=2048,
            max_pixels=8_388_608,
        )
        markdown, structured, parsed = json_to_markdown(raw_text)
        report["results"].append(
            {
                "id": item["id"],
                "page_id": item["page_id"],
                "image_sha256": item["image_sha256"],
                "image_size": list(image.size),
                "elapsed_seconds": round(time.perf_counter() - item_started, 6),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "raw_text": raw_text,
                "structured_text": structured,
                "markdown": markdown,
                "json_parse_complete": parsed,
            }
        )
        print(
            json.dumps(
                {
                    "id": item["id"],
                    "elapsed_seconds": report["results"][-1]["elapsed_seconds"],
                    "output_tokens": output_tokens,
                    "json_parse_complete": parsed,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    report["runtime"] = {
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "cuda": torch.version.cuda,
        "transformers": __import__("transformers").__version__,
        "gpu": torch.cuda.get_device_name(0),
        "offline": True,
        "model_load_seconds": round(load_seconds, 6),
        "experiment_seconds": round(time.perf_counter() - experiment_started, 6),
        "peak_gpu_allocated_mib": round(
            torch.cuda.max_memory_allocated() / (1024 * 1024), 3
        ),
    }
    report["output_health"] = {
        "outputs": len(report["results"]),
        "nonempty_outputs": sum(
            bool(item["raw_text"].strip()) for item in report["results"]
        ),
        "json_parse_complete": sum(
            bool(item["json_parse_complete"]) for item in report["results"]
        ),
        "items_with_nonempty_element_text": sum(
            has_nonempty_element_text(item["structured_text"])
            for item in report["results"]
        ),
        "unicode_replacement_characters": sum(
            item["raw_text"].count("\ufffd") for item in report["results"]
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    report["cost_projection"] = {
        "scope": "100 picture-region tasks, not 100 PDF pages",
        "mean_seconds_per_region": round(
            report["runtime"]["experiment_seconds"] / len(report["results"]), 6
        ),
        "linear_seconds_per_100_regions": round(
            report["runtime"]["experiment_seconds"]
            / len(report["results"])
            * 100,
            6,
        ),
        "pdf_budget_seconds_per_100_pages": 1800,
        "comparable_to_pdf_page_budget": False,
    }
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--image-root", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = run(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "items": report["input_count"],
                "results": len(report["results"]),
                "score_eligible": report["score_eligible"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
