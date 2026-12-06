from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageStat
from pypdf import filters as pypdf_filters
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


POPPLER_AUDIT_DOWNSAMPLE = 4
POPPLER_MIN_CORRELATION = 0.95
POPPLER_MIN_PSNR_DB = 30.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_rank(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest(), 16)


def _white_rgb(image: Image.Image) -> Image.Image:
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        background.alpha_composite(image.convert("RGBA"))
        return background.convert("RGB")
    return image.convert("RGB")


def _wrap(source: Path, target: Path, width: int, height: int, dpi: int) -> None:
    page_width = width * 72.0 / dpi
    page_height = height * 72.0 / dpi
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        suffix=".pdf", dir=target.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        document = canvas.Canvas(
            str(temporary_path),
            pagesize=(page_width, page_height),
            pageCompression=1,
            invariant=1,
        )
        document.drawImage(
            ImageReader(str(source)),
            0,
            0,
            width=page_width,
            height=page_height,
            preserveAspectRatio=False,
            mask="auto",
        )
        document.showPage()
        document.save()
        temporary_path.replace(target)
    finally:
        temporary_path.unlink(missing_ok=True)


def _pdf_geometry(path: Path, width: int, height: int, dpi: int) -> None:
    reader = PdfReader(str(path))
    if len(reader.pages) != 1:
        raise RuntimeError(f"Expected one PDF page: {path}")
    media_box = reader.pages[0].mediabox
    expected_width = width * 72.0 / dpi
    expected_height = height * 72.0 / dpi
    actual_width = float(media_box.width)
    actual_height = float(media_box.height)
    if abs(actual_width - expected_width) > 0.01:
        raise RuntimeError(
            f"PDF width mismatch for {path}: {actual_width} != {expected_width}"
        )
    if abs(actual_height - expected_height) > 0.01:
        raise RuntimeError(
            f"PDF height mismatch for {path}: {actual_height} != {expected_height}"
        )


def _embedded_image_check(source: Path, pdf: Path) -> dict[str, object]:
    reader = PdfReader(str(pdf))
    xobjects = reader.pages[0]["/Resources"]["/XObject"].get_object()
    image_objects = [
        (str(name), reference.get_object())
        for name, reference in xobjects.items()
        if reference.get_object().get("/Subtype") == "/Image"
    ]
    if len(image_objects) != 1:
        raise RuntimeError(
            f"Expected exactly one embedded image in {pdf}, got "
            f"{len(image_objects)}"
        )
    name, image_object = image_objects[0]
    with Image.open(source) as source_image:
        if source_image.mode != "RGB":
            raise RuntimeError(
                f"Exact audit currently requires RGB source pixels: "
                f"{source} is {source_image.mode}"
            )
        source_pixels = source_image.tobytes()
        source_size = source_image.size
    expected_pixel_bytes = source_size[0] * source_size[1] * 3
    pypdf_filters.ZLIB_MAX_OUTPUT_LENGTH = max(
        pypdf_filters.ZLIB_MAX_OUTPUT_LENGTH,
        expected_pixel_bytes + 1024,
    )
    embedded_data = image_object.get_data()
    filters_value = image_object.get("/Filter")
    if isinstance(filters_value, list):
        filters = [str(value) for value in filters_value]
    elif filters_value:
        filters = [str(filters_value)]
    else:
        filters = []
    if "/DCTDecode" in filters:
        with Image.open(io.BytesIO(embedded_data)) as embedded_image:
            embedded_pixels = embedded_image.convert("RGB").tobytes()
        transport = "jpeg-pass-through"
        encoded_stream_byte_equivalent = embedded_data == source.read_bytes()
        if not encoded_stream_byte_equivalent:
            raise RuntimeError(
                f"Embedded JPEG stream is not byte-equivalent for {pdf}"
            )
    else:
        embedded_pixels = embedded_data
        transport = "decoded-rgb-stream"
        encoded_stream_byte_equivalent = None
    embedded_size = (
        int(image_object["/Width"]),
        int(image_object["/Height"]),
    )
    if image_object.get("/ColorSpace") != "/DeviceRGB":
        raise RuntimeError(
            f"Embedded color space is not DeviceRGB in {pdf}: "
            f"{image_object.get('/ColorSpace')}"
        )
    if int(image_object.get("/BitsPerComponent", 0)) != 8:
        raise RuntimeError(
            f"Embedded image is not 8-bit in {pdf}: "
            f"{image_object.get('/BitsPerComponent')}"
        )
    if embedded_size != source_size:
        raise RuntimeError(
            f"Embedded dimensions differ for {pdf}: "
            f"{embedded_size} != {source_size}"
        )
    if embedded_pixels != source_pixels:
        raise RuntimeError(
            f"Embedded RGB pixels are not byte-equivalent for {pdf}"
        )
    pixel_sha256 = hashlib.sha256(source_pixels).hexdigest()
    return {
        "source": str(source),
        "pdf": str(pdf),
        "xobject": name,
        "width": source_size[0],
        "height": source_size[1],
        "mode": "RGB",
        "bits_per_component": 8,
        "pixel_bytes": len(source_pixels),
        "pixel_sha256": pixel_sha256,
        "decoded_pixel_byte_equivalent": True,
        "transport": transport,
        "filters": filters,
        "encoded_stream_byte_equivalent": encoded_stream_byte_equivalent,
    }


def _poppler_compatibility_check(
    pdftoppm: Path,
    source: Path,
    pdf: Path,
    dpi: int,
) -> dict[str, object]:
    with Image.open(source) as source_image:
        source_width, source_height = source_image.size
    with tempfile.TemporaryDirectory(prefix="falconest-omnidoc-audit-") as temp:
        output_stem = Path(temp) / "page"
        command = [
            str(pdftoppm),
            "-f",
            "1",
            "-singlefile",
            "-scale-to-x",
            str(source_width),
            "-scale-to-y",
            str(source_height),
            "-png",
            str(pdf),
            str(output_stem),
        ]
        # The bundled Windows Poppler distribution exposes a .cmd shim rather
        # than an .exe.  CreateProcess cannot execute a batch file directly;
        # invoke it through cmd.exe while keeping normal POSIX paths unchanged.
        if pdftoppm.suffix.lower() in {".cmd", ".bat"}:
            command = ["cmd.exe", "/d", "/c", *command]
        process = subprocess.run(
            command,
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )
        if process.returncode:
            raise RuntimeError(
                f"Poppler failed for {pdf}: {process.stderr.strip()}"
            )
        rendered_path = output_stem.with_suffix(".png")
        with Image.open(source) as source_image, Image.open(
            rendered_path
        ) as rendered_image:
            left = _white_rgb(source_image)
            right = _white_rgb(rendered_image)
            if left.size != right.size:
                raise RuntimeError(
                    f"Rendered dimensions differ for {pdf}: "
                    f"{left.size} != {right.size}"
                )
            difference = ImageChops.difference(left, right)
            extrema = difference.getextrema()
            maximum = max(value[1] for value in extrema)
            mean_absolute = sum(ImageStat.Stat(difference).mean) / 3.0
            changed_bbox = difference.getbbox()
            audit_width = max(1, left.width // POPPLER_AUDIT_DOWNSAMPLE)
            audit_height = max(1, left.height // POPPLER_AUDIT_DOWNSAMPLE)
            audit_size = (audit_width, audit_height)
            left_gray = np.asarray(
                left.convert("L").resize(audit_size, Image.Resampling.LANCZOS),
                dtype=np.float64,
            )
            right_gray = np.asarray(
                right.convert("L").resize(audit_size, Image.Resampling.LANCZOS),
                dtype=np.float64,
            )
            mse = float(np.mean((left_gray - right_gray) ** 2))
            psnr_db = (
                float("inf")
                if mse == 0.0
                else 10.0 * math.log10((255.0**2) / mse)
            )
            correlation = float(
                np.corrcoef(left_gray.ravel(), right_gray.ravel())[0, 1]
            )
            if (
                not math.isfinite(correlation)
                or correlation < POPPLER_MIN_CORRELATION
                or psnr_db < POPPLER_MIN_PSNR_DB
            ):
                raise RuntimeError(
                    f"Poppler compatibility audit failed for {pdf}: "
                    f"correlation={correlation}, psnr_db={psnr_db}"
                )
            return {
                "source": str(source),
                "pdf": str(pdf),
                "width": left.width,
                "height": left.height,
                "max_channel_difference": maximum,
                "mean_absolute_difference": mean_absolute,
                "changed_bbox": list(changed_bbox) if changed_bbox else None,
                "downsample_factor": POPPLER_AUDIT_DOWNSAMPLE,
                "grayscale_correlation": correlation,
                "grayscale_psnr_db": psnr_db,
                "minimum_correlation": POPPLER_MIN_CORRELATION,
                "minimum_psnr_db": POPPLER_MIN_PSNR_DB,
                "passed": True,
            }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Losslessly wrap frozen OmniDocBench page images as PDFs."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--pdftoppm", type=Path)
    parser.add_argument("--verify-count", type=int, default=12)
    parser.add_argument("--audit-workers", type=int, default=4)
    args = parser.parse_args()
    if args.verify_count and not args.pdftoppm:
        parser.error("--pdftoppm is required when --verify-count is non-zero")
    if args.audit_workers < 1:
        parser.error("--audit-workers must be at least 1")

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    records: list[dict[str, object]] = []
    for item in manifest["items"]:
        source = args.dataset_root / item["image_path"]
        target = args.dataset_root / item["pdf_path"]
        if not source.is_file():
            raise FileNotFoundError(source)
        with Image.open(source) as image:
            actual_width, actual_height = image.size
        expected_width = int(item["width"])
        expected_height = int(item["height"])
        if (actual_width, actual_height) != (expected_width, expected_height):
            raise RuntimeError(
                f"Annotation dimensions differ for {source}: "
                f"{(actual_width, actual_height)} != "
                f"{(expected_width, expected_height)}"
            )
        _wrap(source, target, actual_width, actual_height, args.dpi)
        _pdf_geometry(target, actual_width, actual_height, args.dpi)
        records.append(
            {
                "id": item["id"],
                "split": item["split"],
                "image_path": item["image_path"],
                "image_sha256": _sha256(source),
                "pdf_path": item["pdf_path"],
                "pdf_sha256": _sha256(target),
                "width": actual_width,
                "height": actual_height,
                "dpi": args.dpi,
            }
        )

    with ThreadPoolExecutor(max_workers=args.audit_workers) as executor:
        embedded_audit_records = list(
            executor.map(
                _embedded_image_check,
                (
                    args.dataset_root / str(record["image_path"])
                    for record in records
                ),
                (
                    args.dataset_root / str(record["pdf_path"])
                    for record in records
                ),
            )
        )

    audit_records: list[dict[str, object]] = []
    if args.verify_count:
        by_split = {
            split: sorted(
                (record for record in records if record["split"] == split),
                key=lambda record: _stable_rank(str(record["id"])),
            )
            for split in ("dev", "holdout")
        }
        dev_count = args.verify_count // 2
        audit_selection = (
            by_split["dev"][:dev_count]
            + by_split["holdout"][: args.verify_count - dev_count]
        )
        for record in audit_selection:
            audit_records.append(
                _poppler_compatibility_check(
                    args.pdftoppm,
                    args.dataset_root / str(record["image_path"]),
                    args.dataset_root / str(record["pdf_path"]),
                    args.dpi,
                )
            )

    inventory_path = args.inventory or args.dataset_root / "pdf-inventory.json"
    inventory = {
        "schema_version": "1.0",
        "source_manifest": str(args.manifest),
        "page_count": len(records),
        "dpi": args.dpi,
        "wrapper": "single embedded page image with ReportLab",
        "embedded_pixel_audit": {
            "method": (
                "Decoded PDF image XObject compared byte-for-byte with "
                "source RGB pixels"
            ),
            "count": len(embedded_audit_records),
            "records": embedded_audit_records,
        },
        "poppler_compatibility_audit": {
            "method": (
                "Poppler render explicitly scaled to the source pixel "
                "dimensions; dimensions checked exactly and "
                "quarter-resolution luminance compared to "
                "tolerate renderer-specific subpixel antialiasing"
            ),
            "count": len(audit_records),
            "records": audit_records,
        },
        "files": records,
    }
    inventory_path.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "inventory": str(inventory_path),
                "page_count": len(records),
                "embedded_pixel_audit_count": len(embedded_audit_records),
                "poppler_compatibility_audit_count": len(audit_records),
            }
        )
    )


if __name__ == "__main__":
    main()
