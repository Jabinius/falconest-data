from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(
    url: str,
    target: Path,
    *,
    expected_revision: str,
) -> dict[str, Any]:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        with target.open("rb") as handle:
            signature = handle.read(5)
        if target.stat().st_size >= 8 and signature == b"%PDF-":
            return {
                "url": url,
                "repo_commit": expected_revision,
                "bytes": target.stat().st_size,
                "sha256": _sha256(target),
                "reused": True,
            }
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "falconest-benchmark-downloader/1.0"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        repo_commit = response.headers.get("X-Repo-Commit")
        if repo_commit and repo_commit != expected_revision:
            raise RuntimeError(
                f"Repository revision mismatch for {url}: "
                f"{repo_commit} != {expected_revision}"
            )
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            suffix=".download",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                temporary.write(chunk)
    try:
        with temporary_path.open("rb") as handle:
            signature = handle.read(5)
        if temporary_path.stat().st_size < 8 or signature != b"%PDF-":
            raise RuntimeError(f"Downloaded file is not a PDF: {url}")
        temporary_path.replace(target)
    finally:
        temporary_path.unlink(missing_ok=True)
    return {
        "url": url,
        "repo_commit": repo_commit,
        "bytes": target.stat().st_size,
        "sha256": _sha256(target),
        "reused": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download the frozen olmOCR-bench PDF subset."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument(
        "--split",
        choices=("all", "dev", "holdout"),
        default="all",
        help="Download all records or only one frozen split.",
    )
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    dataset = manifest["dataset"]
    revision = str(dataset["revision"])
    mirror = str(dataset["transport_mirror"]).rstrip("/")
    records = []
    selected_items = [
        item
        for item in manifest["items"]
        if args.split == "all" or item["split"] == args.split
    ]
    for item in selected_items:
        source_path = str(item["source_path"])
        encoded_path = quote(source_path, safe="/")
        url = (
            f"{mirror}/datasets/{dataset['name']}/resolve/"
            f"{revision}/{encoded_path}"
        )
        target = args.dataset_root / str(item["local_path"])
        record = _download(url, target, expected_revision=revision)
        records.append(
            {
                "id": item["id"],
                "category": item["category"],
                "split": item["split"],
                "local_path": item["local_path"],
                **record,
            }
        )
    inventory_path = args.inventory or args.dataset_root / "download-inventory.json"
    inventory = {
        "schema_version": "1.0",
        "dataset": dataset["name"],
        "revision": revision,
        "split": args.split,
        "count": len(records),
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
                "count": len(records),
                "bytes": sum(record["bytes"] for record in records),
            }
        )
    )


if __name__ == "__main__":
    main()
