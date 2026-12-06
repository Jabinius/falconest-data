from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
from pathlib import Path
from typing import Any

import oss2

from pipeline.protocol import (
    OUTPUT_PROTOCOL_VERSION,
    PROTOCOL_ROOT,
    verify_protocol_cache,
)
from pipeline.util import PROJECT_ROOT
from worker.config import load_config
from worker.oss_store import OssStore


REMOTE_ROOT = (
    f"research-tools/protocols/document-processing/{OUTPUT_PROTOCOL_VERSION}"
)
LATEST_KEY = "research-tools/protocols/document-processing/latest.json"


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _remote_bytes(bucket: Any, key: str) -> bytes | None:
    try:
        return bucket.get_object(key).read()
    except oss2.exceptions.NoSuchKey:
        return None


def _put_immutable(
    bucket: Any,
    key: str,
    value: bytes,
    media_type: str,
) -> str:
    existing = _remote_bytes(bucket, key)
    if existing is not None:
        if _sha256_bytes(existing) != _sha256_bytes(value):
            raise RuntimeError(
                f"Refusing to overwrite immutable protocol object: {key}"
            )
        return "unchanged"
    bucket.put_object(key, value, headers={"Content-Type": media_type})
    head = bucket.head_object(key)
    if int(head.content_length) != len(value):
        raise RuntimeError(f"OSS size verification failed: {key}")
    downloaded = bucket.get_object(key).read()
    if _sha256_bytes(downloaded) != _sha256_bytes(value):
        raise RuntimeError(f"OSS SHA-256 verification failed: {key}")
    return "uploaded"


def publish(config_path: Path, *, update_latest: bool) -> dict[str, Any]:
    verification = verify_protocol_cache()
    config = load_config(config_path)
    bucket = OssStore(config).bucket(config.oss["default_bucket"])
    names = (
        "protocol.md",
        "document.schema.json",
        "result-manifest.schema.json",
        "release.json",
    )
    objects = []
    for name in names:
        path = PROTOCOL_ROOT / name
        value = path.read_bytes()
        key = f"{REMOTE_ROOT}/{name}"
        media_type = (
            "application/json"
            if path.suffix == ".json"
            else mimetypes.guess_type(path.name)[0] or "text/plain"
        )
        status = _put_immutable(bucket, key, value, media_type)
        objects.append(
            {
                "key": key,
                "status": status,
                "size_bytes": len(value),
                "sha256": _sha256_bytes(value),
            }
        )
    latest_status = "not-requested"
    if update_latest:
        release_value = (PROTOCOL_ROOT / "release.json").read_bytes()
        bucket.put_object(
            LATEST_KEY,
            release_value,
            headers={"Content-Type": "application/json"},
        )
        head = bucket.head_object(LATEST_KEY)
        remote = bucket.get_object(LATEST_KEY).read()
        if (
            int(head.content_length) != len(release_value)
            or _sha256_bytes(remote) != _sha256_bytes(release_value)
        ):
            raise RuntimeError("OSS latest.json verification failed.")
        latest_status = "updated"
    return {
        "protocol": verification,
        "bucket": config.oss["default_bucket"],
        "objects": objects,
        "latest": {"key": LATEST_KEY, "status": latest_status},
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-publish-output-protocol")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    parser.add_argument(
        "--update-latest",
        action="store_true",
        help="Move latest.json only after website and Worker interoperability pass.",
    )
    arguments = parser.parse_args()
    result = publish(arguments.config.resolve(), update_latest=arguments.update_latest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
