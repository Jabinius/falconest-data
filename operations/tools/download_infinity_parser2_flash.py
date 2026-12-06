from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


MODEL_ID = "infly/Infinity-Parser2-Flash"
REVISION = "cfddc4106b0abc4706f05575a164f7dd35d09c46"
EXPECTED_WEIGHT_BYTES = 4_426_558_832
EXPECTED_WEIGHT_SHA256 = (
    "761cb9295e05047bc8628effd7381023458f193955b804098dd332c464f26150"
)
DEFAULT_MIRROR_URL = (
    "https://hf-mirror.com/infly/Infinity-Parser2-Flash/resolve/"
    f"{REVISION}/model.safetensors"
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_safetensors_prefix(path: Path) -> None:
    if path.stat().st_size < 16:
        raise RuntimeError(f"Resume prefix is too small: {path}")
    with path.open("rb") as handle:
        header_length = int.from_bytes(handle.read(8), "little")
        header_start = handle.read(1)
    if not 2 <= header_length <= 100 * 1024 * 1024 or header_start != b"{":
        raise RuntimeError(
            f"Resume prefix is not a Safetensors file prefix: {path}"
        )


def download_range(
    *,
    url: str,
    part_path: Path,
    start: int,
    end: int,
    attempts: int = 5,
) -> Path:
    expected_bytes = end - start + 1
    if part_path.is_file() and part_path.stat().st_size == expected_bytes:
        return part_path

    temp_path = part_path.with_suffix(part_path.suffix + ".tmp")
    for attempt in range(1, attempts + 1):
        temp_path.unlink(missing_ok=True)
        command = [
            "curl.exe",
            "-L",
            "--fail",
            "--silent",
            "--show-error",
            "--connect-timeout",
            "30",
            "--max-time",
            "900",
            "--range",
            f"{start}-{end}",
            "--output",
            str(temp_path),
            url,
        ]
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        actual_bytes = temp_path.stat().st_size if temp_path.exists() else 0
        if completed.returncode == 0 and actual_bytes == expected_bytes:
            temp_path.replace(part_path)
            return part_path
        print(
            "range "
            f"{start}-{end} attempt {attempt}/{attempts} failed: "
            f"exit={completed.returncode}, expected={expected_bytes}, "
            f"actual={actual_bytes}, stderr={completed.stderr.strip()}",
            file=sys.stderr,
            flush=True,
        )
        if attempt < attempts:
            time.sleep(min(2**attempt, 16))
    raise RuntimeError(f"Failed to download byte range {start}-{end}")


def range_download(
    *,
    url: str,
    resume_from: Path,
    weight: Path,
    parallel: int,
    chunk_mib: int,
) -> None:
    resume_from = resume_from.resolve()
    if not resume_from.is_file():
        raise FileNotFoundError(f"Resume prefix does not exist: {resume_from}")
    prefix_bytes = resume_from.stat().st_size
    if prefix_bytes >= EXPECTED_WEIGHT_BYTES:
        raise RuntimeError(
            f"Resume prefix must be shorter than the target: {prefix_bytes}"
        )
    validate_safetensors_prefix(resume_from)

    part_root = weight.parent / ".range-parts"
    part_root.mkdir(parents=True, exist_ok=True)
    chunk_bytes = chunk_mib * 1024 * 1024
    ranges: list[tuple[int, int, Path]] = []
    start = prefix_bytes
    while start < EXPECTED_WEIGHT_BYTES:
        end = min(start + chunk_bytes, EXPECTED_WEIGHT_BYTES) - 1
        part_path = part_root / f"{start:012d}-{end:012d}.part"
        ranges.append((start, end, part_path))
        start = end + 1

    completed_bytes = sum(
        end - start + 1
        for start, end, part_path in ranges
        if part_path.is_file() and part_path.stat().st_size == end - start + 1
    )
    print(
        f"range resume: prefix={prefix_bytes}, remaining="
        f"{EXPECTED_WEIGHT_BYTES - prefix_bytes}, cached={completed_bytes}, "
        f"parts={len(ranges)}, parallel={parallel}",
        flush=True,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
        futures = {
            executor.submit(
                download_range,
                url=url,
                part_path=part_path,
                start=start,
                end=end,
            ): (start, end)
            for start, end, part_path in ranges
        }
        for future in concurrent.futures.as_completed(futures):
            start, end = futures[future]
            future.result()
            completed_bytes += end - start + 1
            print(
                f"range complete: {start}-{end}; downloaded_or_cached="
                f"{completed_bytes}/{EXPECTED_WEIGHT_BYTES - prefix_bytes}",
                flush=True,
            )

    assembled = weight.with_suffix(weight.suffix + ".assembling")
    with assembled.open("wb") as destination, resume_from.open("rb") as source:
        shutil.copyfileobj(source, destination, length=8 * 1024 * 1024)
        for start, end, part_path in ranges:
            expected_bytes = end - start + 1
            if part_path.stat().st_size != expected_bytes:
                raise RuntimeError(f"Range part has wrong size: {part_path}")
            with part_path.open("rb") as part:
                shutil.copyfileobj(part, destination, length=8 * 1024 * 1024)
    if assembled.stat().st_size != EXPECTED_WEIGHT_BYTES:
        raise RuntimeError(
            "Assembled weight size mismatch: "
            f"expected {EXPECTED_WEIGHT_BYTES}, got {assembled.stat().st_size}"
        )
    assembled_sha256 = sha256(assembled)
    if assembled_sha256 != EXPECTED_WEIGHT_SHA256:
        raise RuntimeError(
            "Assembled weight SHA-256 mismatch: "
            f"expected {EXPECTED_WEIGHT_SHA256}, got {assembled_sha256}"
        )
    assembled.replace(weight)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download and verify the pinned Infinity-Parser2-Flash weight."
    )
    parser.add_argument("--local-dir", type=Path, required=True)
    parser.add_argument(
        "--overlay",
        type=Path,
        help="Optional isolated dependency overlay prepended before importing huggingface_hub.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip network access and verify an already placed model.safetensors.",
    )
    parser.add_argument(
        "--range-resume-from",
        type=Path,
        help=(
            "Use a verified-looking sequential Safetensors prefix and download the "
            "remaining exact byte ranges with curl."
        ),
    )
    parser.add_argument(
        "--mirror-url",
        default=DEFAULT_MIRROR_URL,
        help="Pinned immutable URL used only with --range-resume-from.",
    )
    parser.add_argument(
        "--parallel-ranges",
        type=int,
        default=8,
        help="Parallel curl range requests (default: 8).",
    )
    parser.add_argument(
        "--range-chunk-mib",
        type=int,
        default=32,
        help="Range-part size in MiB (default: 32).",
    )
    args = parser.parse_args()

    local_dir = args.local_dir.resolve()
    local_dir.mkdir(parents=True, exist_ok=True)
    weight = local_dir / "model.safetensors"
    if args.verify_only and args.range_resume_from:
        parser.error("--verify-only and --range-resume-from are mutually exclusive")
    if args.parallel_ranges < 1 or args.parallel_ranges > 32:
        parser.error("--parallel-ranges must be between 1 and 32")
    if args.range_chunk_mib < 1 or args.range_chunk_mib > 256:
        parser.error("--range-chunk-mib must be between 1 and 256")

    if args.range_resume_from:
        range_download(
            url=args.mirror_url,
            resume_from=args.range_resume_from,
            weight=weight,
            parallel=args.parallel_ranges,
            chunk_mib=args.range_chunk_mib,
        )
    elif not args.verify_only:
        if args.overlay:
            sys.path.insert(0, str(args.overlay.resolve()))
        from huggingface_hub import snapshot_download

        last_error: Exception | None = None
        for attempt in range(1, 6):
            try:
                snapshot_download(
                    repo_id=MODEL_ID,
                    revision=REVISION,
                    local_dir=local_dir,
                    allow_patterns=["model.safetensors"],
                )
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                print(
                    f"attempt {attempt}/5 failed: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                if attempt < 5:
                    time.sleep(min(2**attempt, 16))
        if last_error is not None:
            raise last_error

    size = weight.stat().st_size
    if size != EXPECTED_WEIGHT_BYTES:
        raise RuntimeError(
            f"Weight size mismatch: expected {EXPECTED_WEIGHT_BYTES}, got {size}"
        )
    weight_sha256 = sha256(weight)
    if weight_sha256 != EXPECTED_WEIGHT_SHA256:
        raise RuntimeError(
            "Weight SHA-256 mismatch: "
            f"expected {EXPECTED_WEIGHT_SHA256}, got {weight_sha256}"
        )
    manifest = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model_id": MODEL_ID,
        "revision": REVISION,
        "weight": {
            "path": str(weight),
            "bytes": size,
            "sha256": weight_sha256,
        },
        "integrity": "verified",
    }
    manifest_path = local_dir / "download-manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
