"""Download and losslessly wrap the candidate public sample-gap queue.

This command is deliberately opt-in: without ``--download`` it only validates
the queue.  Even after a successful download and pixel audit, the resulting
pages remain candidate-only until every compared tool is run on the same frozen
manifest and an independent scoring policy is recorded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024
ALLOWED_HOST = "huggingface.co"
ALLOWED_PREFIX = "/datasets/opendatalab/OmniDocBench/resolve/main/images/"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_url(value: str, filename: str) -> None:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "https" or parsed.netloc.lower() != ALLOWED_HOST:
        raise ValueError(f"refusing non-allowlisted download URL: {value}")
    if not parsed.path.startswith(ALLOWED_PREFIX):
        raise ValueError(f"refusing download outside OmniDocBench images: {value}")
    if Path(urllib.parse.unquote(parsed.path)).name != filename:
        raise ValueError(f"URL filename mismatch: {value} != {filename}")


def download(url: str, target: Path) -> bool:
    """Download atomically and return whether bytes were newly written."""

    if target.is_file():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    temporary.unlink(missing_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "falconest-local-eval/1.0"})
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise RuntimeError(f"download exceeds {MAX_DOWNLOAD_BYTES} bytes: {url}")
                handle.write(chunk)
        if total == 0:
            raise RuntimeError(f"empty download: {url}")
        temporary.replace(target)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--queue",
        type=Path,
        default=None,
        help="candidate queue JSON; defaults to the 20260807 report",
    )
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--pdftoppm", type=Path, default=None)
    args = parser.parse_args()
    if args.download:
        # Import only for the mutating/verification path so ``--help`` and
        # queue validation remain usable in the lightweight project venv.
        from benchmarks.tools.wrap_omnidocbench_pages import (
            _embedded_image_check,
            _pdf_geometry,
            _poppler_compatibility_check,
            _wrap,
        )

    root = args.root.resolve()
    queue_path = (
        args.queue.resolve()
        if args.queue is not None
        else root / "benchmarks" / "reports" / "pdf-public-sample-gap-acquisition-20260807.json"
    )
    queue = read_json(queue_path)
    if queue.get("status") != "QUEUE_PLANNED_NO_DOWNLOAD":
        raise ValueError(f"unexpected queue status: {queue.get('status')}")
    items = queue.get("public_page_queue") or []
    if not items:
        raise ValueError("candidate queue is empty")

    dataset = root / "benchmarks" / "external" / "omnidocbench-v1.7"
    image_root = dataset / "images"
    pdf_root = dataset / "pdf-gap-v1-20260807"
    full_annotations = read_json(dataset / "OmniDocBench.json")
    annotation_by_name = {
        Path(str(page.get("page_info", {}).get("image_path") or "")).name: page
        for page in full_annotations
        if isinstance(page, dict)
    }
    records: list[dict[str, Any]] = []
    annotation_pages: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for item in items:
        filename = Path(str(item.get("image_filename") or "")).name
        if not filename or filename in {".", ".."}:
            failures.append({"image": filename, "error": "invalid filename"})
            continue
        url = str(item.get("download_url") or "")
        try:
            validate_url(url, filename)
            source = image_root / filename
            if args.download:
                downloaded_now = download(url, source)
            else:
                downloaded_now = False
            if not source.is_file():
                raise FileNotFoundError(source)
            with Image.open(source) as image:
                width, height = image.size
                mode = image.mode
            expected_size = (int(item.get("width") or 0), int(item.get("height") or 0))
            if (width, height) != expected_size:
                raise RuntimeError(
                    f"dimension mismatch {(width, height)} != {expected_size}"
                )
            if mode != "RGB":
                raise RuntimeError(f"non-RGB source image mode: {mode}")
            record: dict[str, Any] = {
                "axis": item.get("axis"),
                "id": item.get("id"),
                "image_filename": filename,
                "image_path": f"images/{filename}",
                "image_sha256": sha256(source),
                "pdf_path": f"pdf-gap-v1-20260807/{Path(filename).stem}.pdf",
                "width": width,
                "height": height,
                "dpi": 200,
                "downloaded_now": downloaded_now,
                "download_url": url,
                "status": "DOWNLOADED_NOT_CONVERTED" if not args.download else "DOWNLOADED",
                "score_eligible": False,
            }
            if args.download:
                target = pdf_root / f"{Path(filename).stem}.pdf"
                _wrap(source, target, width, height, 200)
                _pdf_geometry(target, width, height, 200)
                embedded = _embedded_image_check(source, target)
                record["pdf_sha256"] = sha256(target)
                record["embedded_pixel_audit"] = embedded
                if args.pdftoppm is not None:
                    record["poppler_compatibility_audit"] = _poppler_compatibility_check(
                        args.pdftoppm, source, target, 200
                    )
                record["status"] = "WRAPPED_PIXEL_AUDITED"
            records.append(record)
            page = annotation_by_name.get(filename)
            if page is None:
                raise RuntimeError(f"missing annotation for {filename}")
            annotation_pages.append(page)
        except Exception as exc:  # keep the rest of the queue auditable
            failures.append({"image": filename, "error": str(exc)})

    output_root = root / "benchmarks" / "reports"
    manifest_path = output_root / "pdf-public-sample-gap-acquired-20260807.json"
    annotation_path = dataset / "pdf-gap-v1-20260807-annotations.json"
    result = {
        "schema_version": "falconest-public-sample-gap-acquired-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": (
            "WRAPPED_PIXEL_AUDITED"
            if args.download and records and not failures
            else "PARTIAL_OR_DRY_RUN"
        ),
        "download_enabled": args.download,
        "queue_report": str(queue_path.relative_to(root)).replace("\\", "/"),
        "source_dataset": "opendatalab/OmniDocBench",
        "records": records,
        "failures": failures,
        "annotation_manifest": str(annotation_path.relative_to(root)).replace("\\", "/"),
        "score_eligible": False,
        "claim_boundary": (
            "Downloaded and pixel-audited pages are still candidate-only. They are "
            "not conversion scores, not Human Gold, and cannot prove universal 100% fidelity."
        ),
    }
    output_root.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    annotation_path.write_text(
        json.dumps(
            {
                "schema_version": "falconest-public-sample-gap-annotations-1.0",
                "source": "benchmarks/external/omnidocbench-v1.7/OmniDocBench.json",
                "items": annotation_pages,
                "score_eligible": False,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "download_enabled": args.download,
                "records": len(records),
                "failures": len(failures),
                "manifest": str(manifest_path),
                "annotations": str(annotation_path),
            },
            ensure_ascii=False,
        )
    )
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
