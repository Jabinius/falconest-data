from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.run_glm_ocr_transformers import (
    MODEL_ID,
    MODEL_REVISION,
    TEXT_RECOGNITION_PROMPT,
    _sha256,
    generate_page,
    verify_model_manifest,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--page", action="append", required=True, type=int)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-new-tokens", type=int, default=8192)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output}")
    selected_pages = sorted(set(args.page))
    if any(page < 1 for page in selected_pages):
        raise ValueError("Page numbers are one-based and positive")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    import pypdfium2 as pdfium
    import torch
    import transformers
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor

    Image.MAX_IMAGE_PIXELS = None
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)
    model_dir = args.model_dir.resolve()
    model_manifest = verify_model_manifest(model_dir)
    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(
        model_dir, local_files_only=True, trust_remote_code=False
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
    started = time.perf_counter()
    pdf = args.pdf.resolve()
    document = pdfium.PdfDocument(str(pdf))
    records: list[dict[str, Any]] = []
    renders = output / "renders"
    renders.mkdir(parents=True)
    try:
        for page_number in selected_pages:
            if page_number > len(document):
                raise IndexError(page_number)
            page_started = time.perf_counter()
            page = document[page_number - 1]
            try:
                image = (
                    page.render(scale=args.dpi / 72, rev_byteorder=True)
                    .to_pil()
                    .convert("RGB")
                )
            finally:
                page.close()
            image_path = renders / f"page-{page_number:04d}.png"
            image.save(image_path, format="PNG")
            text, input_tokens, output_tokens = generate_page(
                image_path=image_path,
                processor=processor,
                model=model,
                torch=torch,
                max_new_tokens=args.max_new_tokens,
                prompt=TEXT_RECOGNITION_PROMPT,
            )
            records.append(
                {
                    "page": page_number,
                    "status": "COMPLETED",
                    "text": text,
                    "render": str(image_path),
                    "render_sha256": _sha256(image_path),
                    "width": image.width,
                    "height": image.height,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "elapsed_seconds": time.perf_counter() - page_started,
                }
            )
    finally:
        document.close()
    result = {
        "schema_version": "glm-ocr-selected-pdf-pages-v1",
        "status": "COMPLETED",
        "created_at": datetime.now(UTC).isoformat(),
        "source": str(pdf),
        "source_sha256": _sha256(pdf),
        "selected_pages": selected_pages,
        "model": {
            "id": MODEL_ID,
            "revision": MODEL_REVISION,
            "weight_sha256": model_manifest["weight"]["sha256"],
        },
        "runtime": {
            "python": os.sys.version.split()[0],
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "gpu": torch.cuda.get_device_name(0),
            "dpi": args.dpi,
            "max_new_tokens": args.max_new_tokens,
            "model_load_seconds": model_load_seconds,
            "peak_vram_bytes": torch.cuda.max_memory_allocated(),
            "elapsed_seconds": time.perf_counter() - started,
        },
        "policy": {
            "offline": True,
            "prompt": TEXT_RECOGNITION_PROMPT,
            "do_sample": False,
            "gold_used": False,
            "official_sdk_layout_stage_used": False,
        },
        "records": records,
        "claim_boundary": (
            "This is the pinned GLM-OCR model with a whole-page text prompt, not the "
            "official layout-plus-region SDK pipeline."
        ),
    }
    (output / "experiment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "pages": len(records),
                "seconds": result["runtime"]["elapsed_seconds"],
                "peak_vram_bytes": result["runtime"]["peak_vram_bytes"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
