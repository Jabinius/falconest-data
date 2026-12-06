from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from operations.tools.run_glm_ocr_transformers import generate_page
from operations.tools.run_glm_ocr_transformers import verify_model_manifest


FORMULA_PROMPT = "Formula Recognition:"


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def normalized_bbox_to_pixels(
    bbox: list[float],
    width: int,
    height: int,
    *,
    padding: int,
) -> tuple[int, int, int, int]:
    if len(bbox) != 4:
        raise ValueError("bbox must contain four values")
    x1, y1, x2, y2 = bbox
    left = max(0, int(width * float(x1) / 1000) - padding)
    top = max(0, int(height * float(y1) / 1000) - padding)
    right = min(width, int(width * float(x2) / 1000 + 0.9999) + padding)
    bottom = min(height, int(height * float(y2) / 1000 + 0.9999) + padding)
    if right <= left or bottom <= top:
        raise ValueError(f"invalid normalized bbox: {bbox}")
    return left, top, right, bottom


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run pinned GLM-OCR Formula Recognition on every Gold-free formula "
            "block in a local unified document graph."
        )
    )
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--page-image", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--max-new-tokens", type=int, default=2048)
    parser.add_argument("--padding", type=int, default=12)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    output_root = args.output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    if args.padding < 0:
        parser.error("--padding cannot be negative")
    if args.max_new_tokens < 1:
        parser.error("--max-new-tokens must be positive")

    import os

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for the GLM-OCR formula diagnostic")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)

    document = _read_json(args.document.resolve())
    blocks = [
        block
        for block in document.get("blocks", [])
        if isinstance(block, dict)
        and block.get("type") == "formula"
        and block.get("page") == 1
        and isinstance(block.get("bbox"), list)
        and block.get("provenance", {}).get("bbox_coordinate_space")
        == "normalized-1000"
    ]
    if args.limit is not None:
        blocks = blocks[: args.limit]

    model_dir = args.model_dir.resolve()
    manifest = verify_model_manifest(model_dir)
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(
        model_dir,
        local_files_only=True,
        trust_remote_code=False,
    )
    model = AutoModelForImageTextToText.from_pretrained(
        model_dir,
        dtype="auto",
        device_map="auto",
        local_files_only=True,
        trust_remote_code=False,
    )
    model.eval()
    model_load_seconds = time.perf_counter() - load_started
    torch.cuda.reset_peak_memory_stats()

    page_image = Image.open(args.page_image.resolve()).convert("RGB")
    crops_root = output_root / "crops"
    records: list[dict[str, Any]] = []
    started = time.perf_counter()
    started_at = datetime.now(UTC).isoformat()
    for index, block in enumerate(blocks, start=1):
        block_started = time.perf_counter()
        crop_path = crops_root / f"{index:03d}-{block['id']}.png"
        status = "FAILED"
        error: str | None = None
        candidate = ""
        input_tokens = 0
        output_tokens = 0
        pixel_bbox: tuple[int, int, int, int] | None = None
        try:
            pixel_bbox = normalized_bbox_to_pixels(
                [float(value) for value in block["bbox"]],
                page_image.width,
                page_image.height,
                padding=args.padding,
            )
            crop = page_image.crop(pixel_bbox)
            crop_path.parent.mkdir(parents=True, exist_ok=True)
            crop.save(crop_path, format="PNG")
            candidate, input_tokens, output_tokens = generate_page(
                image_path=crop_path,
                processor=processor,
                model=model,
                torch=torch,
                max_new_tokens=args.max_new_tokens,
                prompt=FORMULA_PROMPT,
            )
            status = "COMPLETED"
        except Exception:
            error = traceback.format_exc()
            torch.cuda.empty_cache()

        records.append(
            {
                "index": index,
                "block_id": block["id"],
                "status": status,
                "source_bbox_normalized_1000": block["bbox"],
                "crop_bbox_pixels": list(pixel_bbox) if pixel_bbox else None,
                "crop": str(crop_path),
                "primary_candidate": block.get("markdown") or block.get("text"),
                "auxiliary_candidates": block.get("candidate_alternatives", []),
                "glm_ocr_candidate": candidate,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "elapsed_seconds": time.perf_counter() - block_started,
                "error": error,
            }
        )
        print(
            json.dumps(
                {
                    "index": index,
                    "total": len(blocks),
                    "block_id": block["id"],
                    "status": status,
                    "output_tokens": output_tokens,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    report = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if all(record["status"] == "COMPLETED" for record in records)
            else "PARTIAL_FAILURE"
        ),
        "framework": "glm-ocr",
        "version": manifest["revision"][:12],
        "mode": "layout-guided-formula-crop-diagnostic",
        "model": {
            "id": manifest["model_id"],
            "revision": manifest["revision"],
            "weight_sha256": manifest["weight"]["sha256"],
        },
        "inputs": {
            "document": str(args.document.resolve()),
            "page_image": str(args.page_image.resolve()),
            "formula_block_selection": (
                "all page-1 formula blocks with normalized-1000 bboxes"
            ),
        },
        "policy": {
            "prompt": FORMULA_PROMPT,
            "gold_used_for_selection": False,
            "candidate_replacement_performed": False,
            "holdout_used": False,
            "claim_boundary": (
                "This is a crop-level candidate diagnostic. It does not alter "
                "the current transcription or produce a benchmark score."
            ),
        },
        "runtime": {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "cuda": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0),
            "dtype": str(model.dtype),
            "model_load_seconds": model_load_seconds,
            "peak_vram_bytes": torch.cuda.max_memory_allocated(),
        },
        "expected_blocks": len(blocks),
        "completed_blocks": sum(
            record["status"] == "COMPLETED" for record in records
        ),
        "failed_blocks": sum(
            record["status"] != "COMPLETED" for record in records
        ),
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "records": records,
    }
    _write_json(output_root / "experiment.json", report)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
