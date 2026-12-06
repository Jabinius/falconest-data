from __future__ import annotations

import argparse
import hashlib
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

from operations.tools.run_glm_ocr_formula_crops import FORMULA_PROMPT
from operations.tools.run_glm_ocr_transformers import generate_page, verify_model_manifest


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_object(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(
    audit_path: Path,
    model_dir: Path,
    output_path: Path,
    *,
    max_new_tokens: int,
) -> dict[str, Any]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for this local GLM-OCR diagnostic")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)

    audit_path = audit_path.resolve()
    model_dir = model_dir.resolve()
    output_path = output_path.resolve()
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_path}")
    audit = _read_object(audit_path)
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

    records: list[dict[str, Any]] = []
    started = time.perf_counter()
    for item in audit.get("items", []):
        if not isinstance(item, dict) or item.get("status") != "MAPPED":
            continue
        crop_path = audit_path.parent / str(item["crop"])
        record_started = time.perf_counter()
        candidate = ""
        input_tokens = 0
        output_tokens = 0
        status = "FAILED"
        error: str | None = None
        try:
            candidate, input_tokens, output_tokens = generate_page(
                image_path=crop_path,
                processor=processor,
                model=model,
                torch=torch,
                max_new_tokens=max_new_tokens,
                prompt=FORMULA_PROMPT,
            )
            status = "COMPLETED"
        except Exception:
            error = traceback.format_exc()
            torch.cuda.empty_cache()
        records.append(
            {
                "formula_id": str(item.get("id") or ""),
                "block_id": str(item.get("block_id") or ""),
                "page": item.get("page"),
                "display": bool(item.get("display")),
                "status": status,
                "crop": str(crop_path),
                "crop_sha256": _sha256(crop_path),
                "primary_candidate": str(item.get("latex") or ""),
                "glm_ocr_candidate": candidate,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "elapsed_seconds": time.perf_counter() - record_started,
                "error": error,
            }
        )
        print(
            json.dumps(
                {
                    "formula_id": item.get("id"),
                    "status": status,
                    "candidate": candidate,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    report = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if records and all(item["status"] == "COMPLETED" for item in records)
            else "PARTIAL_FAILURE"
        ),
        "created_at": datetime.now(UTC).isoformat(),
        "framework": "glm-ocr",
        "version": manifest["revision"],
        "mode": "formula-failure-region-candidate-diagnostic",
        "model": {
            "id": manifest["model_id"],
            "revision": manifest["revision"],
            "weight_sha256": manifest["weight"]["sha256"],
        },
        "inputs": {
            "audit": str(audit_path),
            "audit_sha256": _sha256(audit_path),
            "selection": "all mapped residual structural or strict-KaTeX failures",
        },
        "policy": {
            "offline": True,
            "prompt": FORMULA_PROMPT,
            "gold_used_for_selection": False,
            "candidate_replacement_performed": False,
            "holdout_used": False,
            "claim_boundary": (
                "Candidates are independent crop-level evidence only. Renderability "
                "or agreement does not establish mathematical correctness; no main "
                "transcription is changed without exact adjudication."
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
        "expected_items": len(records),
        "completed_items": sum(item["status"] == "COMPLETED" for item in records),
        "failed_items": sum(item["status"] != "COMPLETED" for item in records),
        "elapsed_seconds": time.perf_counter() - started,
        "records": records,
    }
    _write_object(output_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-new-tokens", type=int, default=2048)
    args = parser.parse_args()
    report = run(
        args.audit,
        args.model_dir,
        args.output,
        max_new_tokens=args.max_new_tokens,
    )
    print(json.dumps({key: report[key] for key in ("status", "completed_items", "failed_items", "elapsed_seconds")}, ensure_ascii=False))
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
