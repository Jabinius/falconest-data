from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from operations.tools.run_glm_ocr_transformers import generate_page, verify_model_manifest


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _parse_input(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("input must have the form ID=PATH")
    item_id, path = value.split("=", 1)
    if not item_id.strip() or not path.strip():
        raise argparse.ArgumentTypeError("input ID and PATH must be non-empty")
    return item_id.strip(), Path(path.strip())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", action="append", type=_parse_input, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--prompt", default="Formula Recognition:")
    parser.add_argument("--max-new-tokens", type=int, default=1024)
    args = parser.parse_args()
    output_root = args.output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    if args.max_new_tokens < 1:
        parser.error("--max-new-tokens must be positive")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for the GLM-OCR image diagnostic")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)
    model_dir = args.model_dir.resolve()
    manifest = verify_model_manifest(model_dir)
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

    records: list[dict[str, Any]] = []
    started = time.perf_counter()
    for item_id, input_path in args.input:
        item_started = time.perf_counter()
        status = "FAILED"
        candidate = ""
        error = None
        input_tokens = 0
        output_tokens = 0
        try:
            candidate, input_tokens, output_tokens = generate_page(
                image_path=input_path.resolve(),
                processor=processor,
                model=model,
                torch=torch,
                max_new_tokens=args.max_new_tokens,
                prompt=args.prompt,
            )
            status = "COMPLETED"
        except Exception:
            error = traceback.format_exc()
            torch.cuda.empty_cache()
        records.append(
            {
                "id": item_id,
                "input": str(input_path.resolve()),
                "status": status,
                "candidate": candidate,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "elapsed_seconds": time.perf_counter() - item_started,
                "error": error,
            }
        )
        print(json.dumps(records[-1], ensure_ascii=False), flush=True)

    report = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if all(record["status"] == "COMPLETED" for record in records)
            else "PARTIAL_FAILURE"
        ),
        "framework": "glm-ocr",
        "version": manifest["revision"][:12],
        "mode": "direct-image-candidate-diagnostic",
        "model": {
            "id": manifest["model_id"],
            "revision": manifest["revision"],
            "weight_sha256": manifest["weight"]["sha256"],
        },
        "prompt": args.prompt,
        "gold_used_for_selection": False,
        "candidate_replacement_performed": False,
        "holdout_used": False,
        "runtime": {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "cuda": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0),
            "dtype": str(model.dtype),
            "model_load_seconds": model_load_seconds,
            "peak_vram_bytes": torch.cuda.max_memory_allocated(),
            "elapsed_seconds": time.perf_counter() - started,
        },
        "created_at": datetime.now(UTC).isoformat(),
        "records": records,
        "claim_boundary": (
            "These are local crop candidates only. They do not alter the "
            "transcription and are not benchmark scores."
        ),
    }
    _write_json(output_root / "experiment.json", report)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
