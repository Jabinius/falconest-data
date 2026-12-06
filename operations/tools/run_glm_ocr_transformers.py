from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


MODEL_ID = "zai-org/GLM-OCR"
MODEL_REVISION = "ca5d8b3e287e52589e37c28385d9655ee4372f9d"
TEXT_RECOGNITION_PROMPT = "Text Recognition:"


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model_manifest(model_dir: Path) -> dict[str, Any]:
    manifest = _read_json(model_dir / "download-manifest.json")
    if manifest.get("status") != "VERIFIED":
        raise RuntimeError("GLM-OCR model manifest is not VERIFIED")
    if manifest.get("model_id") != MODEL_ID:
        raise RuntimeError("GLM-OCR model ID does not match the pinned model")
    if manifest.get("revision") != MODEL_REVISION:
        raise RuntimeError("GLM-OCR revision does not match the pinned revision")
    if manifest.get("integrity") != "verified":
        raise RuntimeError("GLM-OCR integrity field is not verified")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise RuntimeError("GLM-OCR model file inventory is missing")
    for record in files:
        if not isinstance(record, dict):
            raise TypeError("GLM-OCR model file record must be an object")
        relative_path = Path(str(record["path"]))
        path = model_dir / relative_path
        if not path.is_file():
            raise FileNotFoundError(f"Pinned model file is missing: {path}")
        if path.stat().st_size != int(record["size_bytes"]):
            raise RuntimeError(f"Pinned model file size differs: {path}")
        actual_sha256 = _sha256(path)
        if actual_sha256 != str(record["sha256"]):
            raise RuntimeError(f"Pinned model file SHA-256 differs: {path}")
    return manifest


def strip_markdown_fence(text: str) -> str:
    value = text.strip()
    value = re.sub(r"^```(?:markdown|md|text)?\s*\n?", "", value, flags=re.I)
    value = re.sub(r"\n?```$", "", value)
    return value.strip()


def render_pdf(
    pdf_path: Path,
    destination: Path,
    dpi: int,
) -> list[dict[str, Any]]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    destination.mkdir(parents=True, exist_ok=True)
    pages: list[dict[str, Any]] = []
    try:
        import fitz
    except ImportError:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(str(pdf_path))
        try:
            for page_number in range(1, len(document) + 1):
                page = document[page_number - 1]
                try:
                    image = (
                        page.render(scale=dpi / 72, rev_byteorder=True)
                        .to_pil()
                        .convert("RGB")
                    )
                finally:
                    page.close()
                image_path = destination / f"page-{page_number:04d}.png"
                image.save(image_path, format="PNG")
                pages.append(
                    {
                        "page": page_number,
                        "image": image_path,
                        "width": image.width,
                        "height": image.height,
                        "sha256": _sha256(image_path),
                        "render_engine": "PDFium",
                    }
                )
        finally:
            document.close()
    else:
        document = fitz.open(pdf_path)
        try:
            matrix = fitz.Matrix(dpi / 72, dpi / 72)
            for page_number, page in enumerate(document, start=1):
                pixmap = page.get_pixmap(matrix=matrix, alpha=False)
                image = Image.open(
                    io.BytesIO(pixmap.tobytes("png"))
                ).convert("RGB")
                image_path = destination / f"page-{page_number:04d}.png"
                image.save(image_path, format="PNG")
                pages.append(
                    {
                        "page": page_number,
                        "image": image_path,
                        "width": image.width,
                        "height": image.height,
                        "sha256": _sha256(image_path),
                        "render_engine": "PyMuPDF",
                    }
                )
        finally:
            document.close()
    return pages


def generate_page(
    *,
    image_path: Path,
    processor: Any,
    model: Any,
    torch: Any,
    max_new_tokens: int,
    prompt: str = TEXT_RECOGNITION_PROMPT,
) -> tuple[str, int, int]:
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "url": str(image_path)},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    inputs = processor.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        return_dict=True,
        return_tensors="pt",
    )
    inputs.pop("token_type_ids", None)
    inputs = {
        key: value.to(model.device) if isinstance(value, torch.Tensor) else value
        for key, value in inputs.items()
    }
    input_tokens = int(inputs["input_ids"].shape[-1])
    with torch.inference_mode():
        generated_ids = model.generate(
            **inputs,
            do_sample=False,
            max_new_tokens=max_new_tokens,
        )
    continuation = generated_ids[0][input_tokens:]
    output_tokens = int(continuation.shape[-1])
    text = processor.decode(
        continuation,
        skip_special_tokens=True,
        clean_up_tokenization_spaces=False,
    )
    return strip_markdown_fence(text), input_tokens, output_tokens


def _report(
    *,
    status: str,
    manifest: dict[str, Any],
    runtime: dict[str, Any],
    records: list[dict[str, Any]],
    expected_documents: int,
    started_at: str,
    started: float,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": status,
        "framework": "glm-ocr",
        "version": MODEL_REVISION[:12],
        "mode": "transformers-whole-page-text-recognition",
        "model": {
            "id": manifest["model_id"],
            "revision": manifest["revision"],
            "weight_sha256": manifest["weight"]["sha256"],
            "integrity": manifest["integrity"],
        },
        "runtime": runtime,
        "policy": {
            "offline": True,
            "prompt": TEXT_RECOGNITION_PROMPT,
            "gold_used_for_decisions": False,
            "header_footer_removed": False,
            "official_sdk_layout_stage_used": False,
            "claim_boundary": (
                "This candidate tests the pinned GLM-OCR model directly on "
                "whole-page renders. It is not the official two-stage SDK "
                "pipeline because PP-DocLayout-V3 is not installed locally."
            ),
        },
        "split": "dev",
        "holdout_used": False,
        "expected_documents": expected_documents,
        "completed_documents": sum(
            record["status"] == "COMPLETED" for record in records
        ),
        "failed_documents": sum(
            record["status"] != "COMPLETED" for record in records
        ),
        "started_at": started_at,
        "updated_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run a pinned, offline GLM-OCR whole-page Transformers candidate "
            "on the olmOCR-bench development split."
        )
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-new-tokens", type=int, default=8192)
    parser.add_argument("--only-id", action="append", default=[])
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    if args.dpi < 72:
        parser.error("--dpi must be at least 72")
    if args.max_new_tokens < 1:
        parser.error("--max-new-tokens must be positive")

    output_root = args.output_root.resolve()
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"

    import torch
    import transformers
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for the GLM-OCR candidate")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)

    model_dir = args.model_dir.resolve()
    model_manifest = verify_model_manifest(model_dir)
    benchmark_manifest = _read_json(args.manifest.resolve())
    items = [
        item
        for item in benchmark_manifest["items"]
        if item.get("split") == "dev"
    ]
    if args.only_id:
        requested_ids = set(args.only_id)
        items = [item for item in items if item["id"] in requested_ids]
        missing_ids = requested_ids - {item["id"] for item in items}
        if missing_ids:
            raise RuntimeError(
                f"Unknown development item IDs: {sorted(missing_ids)}"
            )
    if args.limit is not None:
        items = items[: args.limit]

    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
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

    runtime: dict[str, Any] = {
        "python": os.sys.version.split()[0],
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "cuda": torch.version.cuda,
        "gpu": torch.cuda.get_device_name(0),
        "dtype": str(model.dtype),
        "dpi": args.dpi,
        "max_new_tokens": args.max_new_tokens,
        "model_load_seconds": model_load_seconds,
        "peak_vram_bytes": 0,
    }
    records: list[dict[str, Any]] = []
    outputs_root = output_root / "outputs"
    raw_root = output_root / "raw"
    renders_root = output_root / "renders"

    for index, item in enumerate(items, start=1):
        source = args.dataset_root.resolve() / str(item["local_path"])
        relative = Path(str(item["local_path"]))
        output = outputs_root / relative.with_suffix(".md")
        raw_output = raw_root / relative.with_suffix(".txt")
        render_destination = renders_root / relative.with_suffix("")
        item_started = time.perf_counter()
        page_records: list[dict[str, Any]] = []
        status = "FAILED"
        error: str | None = None
        try:
            rendered_pages = render_pdf(
                source,
                render_destination,
                args.dpi,
            )
            page_outputs: list[str] = []
            for rendered_page in rendered_pages:
                page_started = time.perf_counter()
                page_text, input_tokens, output_tokens = generate_page(
                    image_path=rendered_page["image"],
                    processor=processor,
                    model=model,
                    torch=torch,
                    max_new_tokens=args.max_new_tokens,
                )
                page_outputs.append(page_text)
                page_records.append(
                    {
                        "page": rendered_page["page"],
                        "render": str(rendered_page["image"]),
                        "render_sha256": rendered_page["sha256"],
                        "render_engine": rendered_page["render_engine"],
                        "width": rendered_page["width"],
                        "height": rendered_page["height"],
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "elapsed_seconds": time.perf_counter() - page_started,
                    }
                )
            markdown = "\n\n".join(page_outputs).strip() + "\n"
            output.parent.mkdir(parents=True, exist_ok=True)
            raw_output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(markdown, encoding="utf-8", newline="\n")
            raw_output.write_text(markdown, encoding="utf-8", newline="\n")
            status = "COMPLETED"
        except Exception:
            error = traceback.format_exc()
            torch.cuda.empty_cache()

        records.append(
            {
                "index": index,
                "id": item["id"],
                "category": item["category"],
                "source": str(source),
                "output": str(output),
                "raw_output": str(raw_output),
                "status": status,
                "elapsed_seconds": time.perf_counter() - item_started,
                "pages": page_records,
                "error": error,
            }
        )
        runtime["peak_vram_bytes"] = torch.cuda.max_memory_allocated()
        report = _report(
            status="RUNNING",
            manifest=model_manifest,
            runtime=runtime,
            records=records,
            expected_documents=len(items),
            started_at=started_at,
            started=started,
        )
        _write_json(output_root / "experiment.json", report)
        print(
            json.dumps(
                {
                    "index": index,
                    "total": len(items),
                    "id": item["id"],
                    "status": status,
                    "elapsed_seconds": records[-1]["elapsed_seconds"],
                    "output_tokens": sum(
                        page["output_tokens"] for page in page_records
                    ),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    final_status = (
        "COMPLETED"
        if all(record["status"] == "COMPLETED" for record in records)
        else "PARTIAL_FAILURE"
    )
    final_report = _report(
        status=final_status,
        manifest=model_manifest,
        runtime=runtime,
        records=records,
        expected_documents=len(items),
        started_at=started_at,
        started=started,
    )
    final_report["finished_at"] = datetime.now(UTC).isoformat()
    _write_json(output_root / "experiment.json", final_report)
    return 0 if final_status == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
