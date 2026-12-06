from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from huggingface_hub import hf_hub_download


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download every file named by a frozen Hugging Face subset."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("local_dir", type=Path)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    dataset = manifest["dataset"]
    repo_id = dataset["name"]
    revision = dataset["revision"]
    filenames = sorted({item["image_path"] for item in manifest["items"]})
    args.local_dir.mkdir(parents=True, exist_ok=True)

    files: list[dict[str, object]] = []
    for position, filename in enumerate(filenames, start=1):
        error: Exception | None = None
        downloaded: Path | None = None
        for attempt in range(1, args.retries + 1):
            try:
                downloaded = Path(
                    hf_hub_download(
                        repo_id=repo_id,
                        filename=filename,
                        repo_type="dataset",
                        revision=revision,
                        local_dir=args.local_dir,
                    )
                )
                break
            except Exception as exc:  # network errors vary by transport
                error = exc
                if attempt < args.retries:
                    time.sleep(min(5, 2**attempt))
        if downloaded is None:
            raise RuntimeError(
                f"Failed to download {filename!r} after {args.retries} attempts."
            ) from error
        if not downloaded.is_file() or downloaded.stat().st_size == 0:
            raise RuntimeError(f"Downloaded file is missing or empty: {downloaded}")
        files.append(
            {
                "path": filename,
                "bytes": downloaded.stat().st_size,
                "sha256": _sha256(downloaded),
            }
        )
        print(f"[{position:03d}/{len(filenames):03d}] {filename}", flush=True)

    inventory_path = args.inventory or args.local_dir / "download-inventory.json"
    inventory = {
        "schema_version": "1.0",
        "repo_id": repo_id,
        "revision": revision,
        "manifest": str(args.manifest),
        "file_count": len(files),
        "total_bytes": sum(int(item["bytes"]) for item in files),
        "files": files,
    }
    inventory_path.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "inventory": str(inventory_path),
                "file_count": len(files),
                "total_bytes": inventory["total_bytes"],
            }
        )
    )


if __name__ == "__main__":
    main()
