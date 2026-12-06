from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from pipeline.poppler import default_pdftoppm


ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = ROOT / "benchmarks/challenges/pdf-richtext-adversarial-v1.2"
SOURCE_MANIFEST = SOURCE_ROOT / "manifest.json"
SOURCE_SEMANTIC_MANIFEST = SOURCE_ROOT / "semantic-dev-manifest.json"
DEFAULT_OUTPUT_PDF = ROOT / "output/pdf/pdf-richtext-degradation-matrix-v1.pdf"
DEFAULT_OUTPUT_MANIFEST = ROOT / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json"
SOURCE_PAGES = {
    "mixed-script-adversarial-13": [1, 7, 13],
    "cross-page-table-4": [1, 2, 3, 4],
}
TRANSFORMS: list[dict[str, Any]] = [
    {"id": "clean-raster-200dpi", "kind": "identity"},
    {"id": "rotate-clockwise-2.5deg", "kind": "rotate", "degrees": -2.5},
    {"id": "gaussian-blur-1.2px", "kind": "blur", "radius": 1.2},
    {"id": "low-contrast-0.50", "kind": "contrast", "factor": 0.50},
    {"id": "gaussian-noise-sigma12", "kind": "noise", "sigma": 12.0},
    {"id": "jpeg-quality-28", "kind": "jpeg", "quality": 28},
]
INHERITED_AXES = [
    "page_text",
    "exclusion",
    "reading_order",
    "formula",
    "table",
    "image_semantics",
]
NON_INHERITED_OBJECT_AXES = [
    "link_target",
    "form_interactivity",
    "selectable_span",
    "font_style_object",
]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _poppler_command(executable: Path, arguments: list[str]) -> list[str]:
    if executable.suffix.casefold() in {".cmd", ".bat"}:
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(executable), *arguments]
    return [str(executable), *arguments]


def _render_source_page(pdf: Path, page: int, target: Path, pdftoppm: Path) -> None:
    prefix = target.with_suffix("")
    command = _poppler_command(
        pdftoppm,
        ["-f", str(page), "-l", str(page), "-r", "200", "-singlefile", "-png", str(pdf), str(prefix)],
    )
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not target.is_file():
        raise FileNotFoundError(target)


def _transform(image: Image.Image, spec: dict[str, Any], *, seed: int, scratch: Path) -> Image.Image:
    rgb = image.convert("RGB")
    kind = spec["kind"]
    if kind == "identity":
        return rgb.copy()
    if kind == "rotate":
        rotated = rgb.rotate(
            float(spec["degrees"]),
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor="white",
        )
        scale = min(rgb.width / rotated.width, rgb.height / rotated.height)
        resized = rotated.resize(
            (max(1, round(rotated.width * scale)), max(1, round(rotated.height * scale))),
            Image.Resampling.LANCZOS,
        )
        result = Image.new("RGB", rgb.size, "white")
        result.paste(resized, ((rgb.width - resized.width) // 2, (rgb.height - resized.height) // 2))
        return result
    if kind == "blur":
        return rgb.filter(ImageFilter.GaussianBlur(float(spec["radius"])))
    if kind == "contrast":
        return ImageEnhance.Contrast(rgb).enhance(float(spec["factor"]))
    if kind == "noise":
        array = np.asarray(rgb, dtype=np.int16)
        generator = np.random.default_rng(seed)
        noise = generator.normal(0.0, float(spec["sigma"]), array.shape)
        return Image.fromarray(np.clip(array + noise, 0, 255).astype(np.uint8), "RGB")
    if kind == "jpeg":
        temporary = scratch / f"jpeg-{seed}.jpg"
        rgb.save(temporary, format="JPEG", quality=int(spec["quality"]), optimize=False, progressive=False)
        with Image.open(temporary) as decoded:
            return decoded.convert("RGB")
    raise ValueError(f"Unknown degradation transform: {kind}")


def _page_lookup(manifest: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, int], dict[str, Any]]]:
    documents = {
        str(item["id"]): item
        for item in manifest.get("documents", [])
        if isinstance(item, dict) and item.get("id")
    }
    pages: dict[tuple[str, int], dict[str, Any]] = {}
    for document_id, document in documents.items():
        for page in document.get("pages", []):
            if isinstance(page, dict):
                pages[(document_id, int(page["page_number"]))] = page
    return documents, pages


def build(output_pdf: Path, output_manifest: Path, pdftoppm: Path) -> dict[str, Any]:
    output_pdf = output_pdf.resolve()
    output_manifest = output_manifest.resolve()
    if output_pdf.exists() or output_manifest.exists():
        raise FileExistsError("Refusing to overwrite frozen degradation matrix")
    source_manifest = _read(SOURCE_MANIFEST)
    semantic_manifest = _read(SOURCE_SEMANTIC_MANIFEST)
    documents, pages = _page_lookup(source_manifest)
    semantic_by_id = {
        str(item["id"]): item
        for item in semantic_manifest.get("items", [])
        if isinstance(item, dict)
    }
    for document_id, selected_pages in SOURCE_PAGES.items():
        document = documents.get(document_id)
        semantic = semantic_by_id.get(document_id)
        if document is None or semantic is None:
            raise ValueError(f"Source semantic document is missing: {document_id}")
        source_pdf = SOURCE_ROOT / str(document["path"])
        if _sha(source_pdf) != semantic.get("sha256"):
            raise ValueError(f"Source PDF SHA mismatch: {document_id}")
        if any((document_id, page) not in pages for page in selected_pages):
            raise ValueError(f"Selected source page is missing from Gold: {document_id}")

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    scratch_parent = ROOT / "tmp/pdfs"
    scratch_parent.mkdir(parents=True, exist_ok=True)
    lineage: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="degradation-v1-", dir=scratch_parent) as temporary:
        scratch = Path(temporary)
        rendered: dict[tuple[str, int], Path] = {}
        for document_id, selected_pages in SOURCE_PAGES.items():
            source_pdf = SOURCE_ROOT / str(documents[document_id]["path"])
            for page in selected_pages:
                target = scratch / f"{document_id}-p{page:04d}.png"
                _render_source_page(source_pdf, page, target, pdftoppm)
                rendered[(document_id, page)] = target

        pdf = canvas.Canvas(str(output_pdf), pageCompression=1, invariant=1)
        output_page = 0
        for document_id, selected_pages in SOURCE_PAGES.items():
            source_pdf = SOURCE_ROOT / str(documents[document_id]["path"])
            for page in selected_pages:
                source_gold = pages[(document_id, page)]
                rendered_path = rendered[(document_id, page)]
                with Image.open(rendered_path) as source_image:
                    source_rgb = source_image.convert("RGB")
                for transform_index, transform in enumerate(TRANSFORMS):
                    output_page += 1
                    seed = int(hashlib.sha256(f"{document_id}:{page}:{transform['id']}".encode()).hexdigest()[:16], 16)
                    transformed = _transform(source_rgb, transform, seed=seed, scratch=scratch)
                    transformed_path = scratch / f"out-{output_page:04d}.png"
                    transformed.save(transformed_path, format="PNG", optimize=False)
                    width_points = transformed.width * 72.0 / 200.0
                    height_points = transformed.height * 72.0 / 200.0
                    pdf.setPageSize((width_points, height_points))
                    pdf.drawImage(ImageReader(transformed), 0, 0, width=width_points, height=height_points)
                    pdf.showPage()
                    lineage.append(
                        {
                            "output_page": output_page,
                            "id": f"degrade-{document_id}-p{page:04d}-{transform['id']}",
                            "source_document_id": document_id,
                            "source_pdf": str(source_pdf.relative_to(ROOT)).replace("\\", "/"),
                            "source_pdf_sha256": _sha(source_pdf),
                            "source_page": page,
                            "source_page_gold_sha256": _canonical_sha(source_gold),
                            "source_render_sha256": _sha(rendered_path),
                            "transformed_raster_sha256": _sha(transformed_path),
                            "transform": transform,
                            "seed": seed if transform["kind"] == "noise" else None,
                            "inherited_semantic_axes": INHERITED_AXES,
                            "non_inherited_object_axes": NON_INHERITED_OBJECT_AXES,
                            "gold_lineage": "derived-from-the-same-source-page-not-an-independent-semantic-sample",
                        }
                    )
        pdf.save()

    reader = PdfReader(output_pdf)
    if len(reader.pages) != len(lineage):
        raise ValueError("Generated degradation PDF page count mismatch")
    if any((page.extract_text() or "").strip() for page in reader.pages):
        raise ValueError("Degradation matrix must remain image-only")
    source_occurrences = Counter(
        (item["source_document_id"], item["source_page"]) for item in lineage
    )
    result = {
        "schema_version": "falconest-pdf-degradation-matrix-1.0",
        "suite_id": "pdf-richtext-degradation-v1",
        "status": "FROZEN_GENERATED_UNEVALUATED",
        "created_at": datetime.now(UTC).isoformat(),
        "split": "development",
        "holdout": False,
        "gold_used_for_development": True,
        "source_suite": str(SOURCE_MANIFEST.relative_to(ROOT)).replace("\\", "/"),
        "source_suite_sha256": _sha(SOURCE_MANIFEST),
        "source_semantic_manifest": str(SOURCE_SEMANTIC_MANIFEST.relative_to(ROOT)).replace("\\", "/"),
        "source_semantic_manifest_sha256": _sha(SOURCE_SEMANTIC_MANIFEST),
        "output_pdf": str(output_pdf.relative_to(ROOT)).replace("\\", "/"),
        "output_pdf_sha256": _sha(output_pdf),
        "summary": {
            "source_documents": len(SOURCE_PAGES),
            "independent_source_pages": len(source_occurrences),
            "transforms_per_source_page": len(TRANSFORMS),
            "derived_pages": len(lineage),
            "effective_independent_semantic_pages": len(source_occurrences),
            "image_only_pages": len(lineage),
            "u_fffd_in_manifest": 0,
        },
        "transforms": TRANSFORMS,
        "scoring_contract": {
            "same_semantic_gold_inherited_across_degradations": True,
            "count_derived_pages_as_independent_semantic_pages": False,
            "score_object_axes_on_rasterized_pages": False,
            "inherited_semantic_axes": INHERITED_AXES,
            "excluded_object_axes": NON_INHERITED_OBJECT_AXES,
            "all_pages_remain_in_scope": True,
            "failed_pages_receive_zero_not_removal": True,
        },
        "page_lineage": lineage,
        "evaluation": {
            "status": "NOT_RUN",
            "methods": [],
            "score_eligible": False,
        },
        "claim_boundary": (
            "This development matrix measures robustness to six imaging transformations over seven "
            "independent synthetic semantic pages. Its 42 derived pages are not 42 independent Gold "
            "samples. Rasterization intentionally removes link, form, selectable-span and font-object "
            "semantics, so those axes are excluded rather than counted as failures or successes."
        ),
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if "\ufffd" in payload:
        raise ValueError("Manifest contains U+FFFD")
    output_manifest.write_text(payload, encoding="utf-8", newline="\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-pdf", type=Path, default=DEFAULT_OUTPUT_PDF)
    parser.add_argument("--output-manifest", type=Path, default=DEFAULT_OUTPUT_MANIFEST)
    parser.add_argument("--pdftoppm", type=Path, default=default_pdftoppm())
    args = parser.parse_args()
    if args.pdftoppm is None or not args.pdftoppm.is_file():
        raise FileNotFoundError("pdftoppm is required")
    result = build(args.output_pdf, args.output_manifest, args.pdftoppm)
    print(json.dumps({"status": result["status"], **result["summary"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
