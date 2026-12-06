from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


OFFICIAL_SOURCE_COMMIT = "06e7a8b880379c5087fbc311048161007a832806"
MODEL_REVISION = "cfddc4106b0abc4706f05575a164f7dd35d09c46"

PROMPT_DOC2JSON = """
- Extract layout information from the provided PDF image.
- For each layout element, output its bbox, category, and the text content within the bbox.
- Bbox format: [x1, y1, x2, y2].
- Allowed layout categories: ['header', 'title', 'text', 'figure', 'table', 'formula', 'figure_caption', 'table_caption', 'formula_caption', 'figure_footnote', 'table_footnote', 'page_footnote', 'footer'].
- Text extraction and formatting:
  1) For 'figure', the text field must be an empty string.
  2) For 'formula', format text as LaTeX.
  3) For 'table', format text as HTML.
  4) For all other categories (e.g., text, title), format text as Markdown.
- The output text must be exactly the original text from the image, with no translation or rewriting.
- Sort all layout elements in human reading order.
- Final output must be a single JSON object.
"""

PROMPT_DOC2MD = """
You are an AI assistant specialized in converting PDF images to Markdown format. Please follow these instructions for the conversion:

1. Text Processing:
- Accurately recognize all text content in the PDF image without guessing or inferring.
- Convert the recognized text into Markdown format.
- Maintain the original document structure, including headings, paragraphs, lists, etc.

2. Mathematical Formula Processing:
- Convert all mathematical formulas to LaTeX format.
- Enclose inline formulas with $ $. For example: This is an inline formula $E = mc^2$
- Enclose block formulas with $$ $$. For example: $$\\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$$

3. Table Processing:
- Convert tables to HTML format.

4. Figure Handling:
- Ignore figures content in the PDF image. Do not attempt to describe or convert images.

5. Output Format:
- Ensure the output Markdown document has a clear structure with appropriate line breaks between elements.
- For complex layouts, try to maintain the original document's structure and format as closely as possible.

Please strictly follow these guidelines to ensure accuracy and consistency in the conversion. Your task is to accurately convert the content of the PDF image into Markdown format without adding any extra explanations or comments.
"""


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_official_postprocessor(source_root: Path) -> tuple[Any, dict[str, str]]:
    utils_path = (
        source_root
        / "Infinity-Parser2"
        / "evaluation"
        / "olmocr-bench"
        / "utils.py"
    )
    prompts_path = (
        source_root
        / "Infinity-Parser2"
        / "infinity_parser2"
        / "prompts.py"
    )
    if not utils_path.is_file() or not prompts_path.is_file():
        raise FileNotFoundError(
            f"Pinned Infinity-Parser2 source is incomplete under {source_root}"
        )
    spec = importlib.util.spec_from_file_location(
        "infinity_parser2_official_eval_utils",
        utils_path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load official postprocessor: {utils_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def postprocess(text: str, parent_name: str) -> str:
        if parent_name in ("multi_column", "tables"):
            text = module.convert_latex_in_markdown(text)
            text = module.apply_synonym_map(text)
        if parent_name in ("arxiv_math", "old_scans_math"):
            text = module.latex_formula_normalization(text, parent_name)
        return text

    return postprocess, {
        str(utils_path): sha256(utils_path),
        str(prompts_path): sha256(prompts_path),
    }


def render_pdf(pdf_path: Path, dpi: int) -> list[Any]:
    import fitz
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    document = fitz.open(pdf_path)
    images = []
    try:
        matrix = fitz.Matrix(dpi / 72, dpi / 72)
        for page in document:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            images.append(
                Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
            )
    finally:
        document.close()
    return images


def strip_markdown_fence(text: str) -> str:
    value = text.strip()
    value = re.sub(r"^```(?:markdown|json)?\s*\n?", "", value)
    value = re.sub(r"\n?```$", "", value)
    return value.strip()


def json_to_markdown(raw_text: str) -> tuple[str, str, bool]:
    """Mirror the official list-to-Markdown behavior without Gold-aware edits."""
    extracted = strip_markdown_fence(raw_text)
    left_square = extracted.find("[")
    left_brace = extracted.find("{")
    start_candidates = [value for value in (left_square, left_brace) if value >= 0]
    if start_candidates:
        extracted = extracted[min(start_candidates) :]
    end = max(extracted.rfind("]"), extracted.rfind("}"))
    if end >= 0:
        extracted = extracted[: end + 1]

    try:
        payload = json.loads(extracted)
    except json.JSONDecodeError:
        return extracted, extracted, False

    if isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
    else:
        return extracted, extracted, False

    parts = [
        str(item["text"])
        for item in items
        if item.get("text")
        and item.get("category") not in ("header", "footer", "page_footnote")
    ]
    markdown = "\n\n".join(parts) if parts else extracted
    return markdown, json.dumps(payload, ensure_ascii=False, indent=2), True


def generate_page(
    *,
    image: Any,
    prompt: str,
    processor: Any,
    model: Any,
    torch: Any,
    process_vision_info: Any,
    max_new_tokens: int,
    min_pixels: int,
    max_pixels: int,
) -> tuple[str, int, int]:
    conversations = [
        [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "image": image,
                        "min_pixels": min_pixels,
                        "max_pixels": max_pixels,
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ]
    ]
    texts = processor.apply_chat_template(
        conversations,
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    image_inputs, _ = process_vision_info(
        conversations,
        image_patch_size=16,
    )
    inputs = processor(
        text=texts,
        images=image_inputs,
        do_resize=False,
        padding=True,
        return_tensors="pt",
    )
    inputs.pop("token_type_ids", None)
    inputs = {
        key: value.to(model.device) if isinstance(value, torch.Tensor) else value
        for key, value in inputs.items()
    }
    input_tokens = int(inputs["input_ids"].shape[-1])
    with torch.inference_mode():
        generated = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            temperature=0.0,
            top_p=1.0,
        )
    trimmed = [
        output_ids[len(input_ids) :]
        for input_ids, output_ids in zip(inputs["input_ids"], generated)
    ]
    output_tokens = int(trimmed[0].shape[-1])
    text = processor.batch_decode(
        trimmed,
        skip_special_tokens=True,
        clean_up_tokenization_spaces=False,
    )[0]
    return text, input_tokens, output_tokens


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run pinned Infinity-Parser2-Flash on olmOCR-bench dev PDFs."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--official-source-root", type=Path, required=True)
    parser.add_argument(
        "--task-type",
        choices=("doc2json", "doc2md"),
        default="doc2json",
    )
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-new-tokens", type=int, default=32768)
    parser.add_argument("--min-pixels", type=int, default=2048)
    parser.add_argument("--max-pixels", type=int, default=16_777_216)
    parser.add_argument(
        "--only-id",
        action="append",
        default=[],
        help="Development item ID to run; repeat only for explicitly labeled smoke runs.",
    )
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.min_pixels < 1 or args.max_pixels < args.min_pixels:
        parser.error("--max-pixels must be greater than or equal to --min-pixels")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    sys.path.insert(0, str(args.overlay.resolve()))
    import torch
    from qwen_vl_utils import process_vision_info
    from transformers import AutoModelForImageTextToText, AutoProcessor

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required for this experiment")
    torch.manual_seed(0)
    torch.cuda.manual_seed_all(0)
    official_postprocess, official_source_hashes = load_official_postprocessor(
        args.official_source_root.resolve()
    )
    model_dir = args.model_dir.resolve()
    weight_manifest = read_json(model_dir / "download-manifest.json")
    if (
        weight_manifest.get("revision") != MODEL_REVISION
        or weight_manifest.get("integrity") != "verified"
    ):
        raise RuntimeError("Pinned model integrity manifest is missing or invalid")

    manifest = read_json(args.manifest.resolve())
    items = [item for item in manifest["items"] if item["split"] == "dev"]
    if args.only_id:
        requested_ids = set(args.only_id)
        items = [item for item in items if item["id"] in requested_ids]
        missing_ids = requested_ids - {item["id"] for item in items}
        if missing_ids:
            raise RuntimeError(f"Unknown development item IDs: {sorted(missing_ids)}")
    if args.limit is not None:
        items = items[: args.limit]
    output_root = args.output_root.resolve()
    outputs_root = output_root / "outputs"
    raw_root = output_root / "raw"
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()

    load_started = time.perf_counter()
    processor = AutoProcessor.from_pretrained(model_dir, local_files_only=True)
    model = AutoModelForImageTextToText.from_pretrained(
        model_dir,
        torch_dtype=torch.float16,
        device_map="auto",
        local_files_only=True,
    )
    model.eval()
    model_load_seconds = time.perf_counter() - load_started
    torch.cuda.reset_peak_memory_stats()

    prompt = PROMPT_DOC2JSON if args.task_type == "doc2json" else PROMPT_DOC2MD
    records: list[dict[str, Any]] = []
    for index, item in enumerate(items, start=1):
        source = args.dataset_root.resolve() / str(item["local_path"])
        output = outputs_root / Path(str(item["local_path"])).with_suffix(".md")
        raw_output = raw_root / Path(str(item["local_path"])).with_suffix(".txt")
        structured_output = raw_root / Path(str(item["local_path"])).with_suffix(
            ".json"
        )
        item_started = time.perf_counter()
        page_records: list[dict[str, Any]] = []
        status = "FAILED"
        error: str | None = None
        json_parse_complete: bool | None = None
        try:
            pages = render_pdf(source, args.dpi)
            markdown_pages: list[str] = []
            raw_pages: list[str] = []
            structured_pages: list[str] = []
            parse_flags: list[bool] = []
            for page_number, image in enumerate(pages, start=1):
                page_started = time.perf_counter()
                raw_text, input_tokens, output_tokens = generate_page(
                    image=image,
                    prompt=prompt,
                    processor=processor,
                    model=model,
                    torch=torch,
                    process_vision_info=process_vision_info,
                    max_new_tokens=args.max_new_tokens,
                    min_pixels=args.min_pixels,
                    max_pixels=args.max_pixels,
                )
                if args.task_type == "doc2json":
                    markdown, structured, parsed = json_to_markdown(raw_text)
                    structured_pages.append(structured)
                    parse_flags.append(parsed)
                else:
                    markdown = strip_markdown_fence(raw_text)
                markdown_pages.append(markdown)
                raw_pages.append(raw_text)
                page_records.append(
                    {
                        "page": page_number,
                        "width": image.width,
                        "height": image.height,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "elapsed_seconds": time.perf_counter() - page_started,
                    }
                )

            output.parent.mkdir(parents=True, exist_ok=True)
            raw_output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                "\n\n".join(markdown_pages).strip() + "\n",
                encoding="utf-8",
            )
            raw_output.write_text(
                "\n\n".join(raw_pages).strip() + "\n",
                encoding="utf-8",
            )
            if args.task_type == "doc2json":
                structured_output.parent.mkdir(parents=True, exist_ok=True)
                structured_output.write_text(
                    "\n".join(structured_pages).strip() + "\n",
                    encoding="utf-8",
                )
                json_parse_complete = all(parse_flags)
            markdown_text = output.read_text(encoding="utf-8")
            markdown_text = official_postprocess(
                markdown_text,
                source.parent.name,
            )
            output.write_text(markdown_text, encoding="utf-8")
            status = "COMPLETED"
        except Exception:
            error = traceback.format_exc()
            torch.cuda.empty_cache()

        record = {
            "index": index,
            "id": item["id"],
            "category": item["category"],
            "source": str(source),
            "output": str(output),
            "raw_output": str(raw_output),
            "structured_output": (
                str(structured_output) if args.task_type == "doc2json" else None
            ),
            "status": status,
            "elapsed_seconds": time.perf_counter() - item_started,
            "json_parse_complete": json_parse_complete,
            "pages": page_records,
            "error": error,
        }
        records.append(record)
        report = {
            "schema_version": "1.0",
            "status": "RUNNING",
            "framework": "infinity-parser2-flash",
            "version": MODEL_REVISION[:12],
            "mode": (
                f"transformers-{args.task_type}-fp16-"
                f"p{args.max_pixels}"
            ),
            "model": {
                "id": weight_manifest["model_id"],
                "revision": MODEL_REVISION,
                "weight_sha256": weight_manifest["weight"]["sha256"],
                "official_source_commit": OFFICIAL_SOURCE_COMMIT,
                "official_source_sha256": official_source_hashes,
            },
            "runtime": {
                "torch": torch.__version__,
                "cuda": torch.version.cuda,
                "gpu": torch.cuda.get_device_name(0),
                "transformers": __import__("transformers").__version__,
                "offline": True,
                "dpi": args.dpi,
                "min_pixels": args.min_pixels,
                "max_pixels": args.max_pixels,
                "max_new_tokens": args.max_new_tokens,
                "model_load_seconds": model_load_seconds,
                "peak_vram_bytes": torch.cuda.max_memory_allocated(),
            },
            "split": "dev",
            "holdout_used": False,
            "expected_documents": len(items),
            "completed_documents": sum(
                record["status"] == "COMPLETED" for record in records
            ),
            "failed_documents": sum(
                record["status"] != "COMPLETED" for record in records
            ),
            "started_at": started_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "records": records,
        }
        write_json(output_root / "experiment.json", report)
        print(
            json.dumps(
                {
                    "index": index,
                    "total": len(items),
                    "id": item["id"],
                    "status": status,
                    "elapsed_seconds": record["elapsed_seconds"],
                    "json_parse_complete": json_parse_complete,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    report["status"] = (
        "COMPLETED"
        if all(record["status"] == "COMPLETED" for record in records)
        else "PARTIAL_FAILURE"
    )
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    report["elapsed_seconds"] = time.perf_counter() - started
    report["runtime"]["peak_vram_bytes"] = torch.cuda.max_memory_allocated()
    write_json(output_root / "experiment.json", report)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
