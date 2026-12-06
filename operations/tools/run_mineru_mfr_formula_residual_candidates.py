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

import numpy as np
from PIL import Image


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


def _integrity_records(
    integrity: dict[str, Any], model_subpath: str
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    needle = model_subpath.replace("\\", "/").casefold() + "/"
    for model in integrity.get("models", []):
        if not isinstance(model, dict):
            continue
        for item in model.get("files", []):
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").replace("\\", "/")
            if needle in path.casefold():
                records.append(
                    {
                        "path": path,
                        "bytes": int(item.get("bytes") or 0),
                        "sha256": str(item.get("sha256") or ""),
                    }
                )
    if not records:
        raise RuntimeError(f"No integrity records found for {model_subpath}")
    return records


def run(
    audit_path: Path,
    model_root: Path,
    integrity_path: Path,
    output_path: Path,
    *,
    backend: str,
    device: str,
    block_type: str | None = None,
) -> dict[str, Any]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["MODELSCOPE_OFFLINE"] = "1"

    import torch
    import transformers

    audit_path = audit_path.resolve()
    model_root = model_root.resolve()
    integrity_path = integrity_path.resolve()
    output_path = output_path.resolve()
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_path}")
    if device.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable")

    if backend == "unimernet_small":
        from mineru.model.mfr.unimernet.Unimernet import UnimernetModel

        model_subpath = "models/MFR/unimernet_hf_small_2503"
        weight_dir = model_root / "unimernet_hf_small_2503"
        model_class = UnimernetModel
    elif backend == "pp_formulanet_plus_m":
        from mineru.model.mfr.pp_formulanet_plus_m.predict_formula import (
            FormulaRecognizer,
        )

        model_subpath = "models/MFR/pp_formulanet_plus_m"
        weight_dir = model_root / "pp_formulanet_plus_m"
        model_class = FormulaRecognizer
    else:
        raise ValueError(f"Unsupported backend: {backend}")

    audit = _read_object(audit_path)
    integrity = _read_object(integrity_path)
    integrity_records = _integrity_records(integrity, model_subpath)
    if not weight_dir.is_dir():
        raise FileNotFoundError(weight_dir)

    torch.manual_seed(0)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(0)
        torch.cuda.reset_peak_memory_stats()
    load_started = time.perf_counter()
    model = model_class(str(weight_dir), device)
    model_load_seconds = time.perf_counter() - load_started

    records: list[dict[str, Any]] = []
    started = time.perf_counter()
    for item in audit.get("items", []):
        if not isinstance(item, dict) or item.get("status") != "MAPPED":
            continue
        if block_type is not None and item.get("block_type") != block_type:
            continue
        crop_path = audit_path.parent / str(item["crop"])
        record_started = time.perf_counter()
        status = "FAILED"
        candidate = ""
        error: str | None = None
        try:
            image = np.asarray(Image.open(crop_path).convert("RGB"))
            height, width = image.shape[:2]
            result = model.predict(
                [
                    {
                        "label": (
                            "display_formula"
                            if bool(item.get("display"))
                            else "inline_formula"
                        ),
                        "bbox": [0, 0, width, height],
                    }
                ],
                image,
                batch_size=1,
            )
            candidate = str(result[0].get("latex") or "") if result else ""
            status = "COMPLETED" if candidate.strip() else "EMPTY_OUTPUT"
        except Exception:
            error = traceback.format_exc()
            if torch.cuda.is_available():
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
                "mfr_candidate": candidate,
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

    completed = sum(item["status"] == "COMPLETED" for item in records)
    report = {
        "schema_version": "1.0",
        "status": "COMPLETED" if records and completed == len(records) else "PARTIAL_FAILURE",
        "created_at": datetime.now(UTC).isoformat(),
        "framework": "mineru-mfr",
        "framework_version": str(integrity.get("version") or ""),
        "backend": backend,
        "mode": "formula-failure-region-candidate-diagnostic",
        "model": {
            "weight_dir": str(weight_dir),
            "integrity_manifest": str(integrity_path),
            "integrity_manifest_sha256": _sha256(integrity_path),
            "files": integrity_records,
        },
        "inputs": {
            "audit": str(audit_path),
            "audit_sha256": _sha256(audit_path),
            "selection": (
                "all mapped residual structural or strict-KaTeX failures"
                if block_type is None
                else f"mapped residual failures with block_type={block_type}"
            ),
        },
        "policy": {
            "offline": True,
            "gold_used_for_selection": False,
            "candidate_replacement_performed": False,
            "holdout_used": False,
            "current_framework_pointer_changed": False,
            "claim_boundary": (
                "Specialist MFR outputs are crop-level candidates only. Nonempty "
                "or renderable output is not exact formula correctness."
            ),
        },
        "runtime": {
            "python": sys.version.split()[0],
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "cuda": torch.version.cuda,
            "device": device,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "model_load_seconds": model_load_seconds,
            "peak_vram_bytes": (
                torch.cuda.max_memory_allocated() if torch.cuda.is_available() else 0
            ),
        },
        "expected_items": len(records),
        "completed_items": completed,
        "failed_or_empty_items": len(records) - completed,
        "elapsed_seconds": time.perf_counter() - started,
        "records": records,
    }
    _write_object(output_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--integrity", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--backend",
        required=True,
        choices=("unimernet_small", "pp_formulanet_plus_m"),
    )
    parser.add_argument("--device", default="cuda")
    parser.add_argument(
        "--block-type",
        choices=("formula", "paragraph"),
        help="Optionally restrict inference to one mapped source block type.",
    )
    args = parser.parse_args()
    report = run(
        args.audit,
        args.model_root,
        args.integrity,
        args.output,
        backend=args.backend,
        device=args.device,
        block_type=args.block_type,
    )
    print(
        json.dumps(
            {
                key: report[key]
                for key in (
                    "status",
                    "backend",
                    "completed_items",
                    "failed_or_empty_items",
                    "elapsed_seconds",
                )
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
