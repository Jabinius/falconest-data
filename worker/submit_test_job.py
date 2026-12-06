from __future__ import annotations

import argparse
import json
import mimetypes
import os
from pathlib import Path

from operations.admin_api.app import create_distributed_job
from pipeline.util import PROJECT_ROOT, sha256_file
from worker.config import load_config


def _apply_private_environment(config_path: Path) -> None:
    config = load_config(config_path)
    values = {
        "FALCONEST_MYSQL_HOST": config.mysql["host"],
        "FALCONEST_MYSQL_PORT": config.mysql["port"],
        "FALCONEST_MYSQL_DATABASE": config.mysql["database"],
        "FALCONEST_MYSQL_USER": config.mysql["user"],
        "FALCONEST_MYSQL_PASSWORD": config.mysql["password"],
        "FALCONEST_OSS_ENDPOINT": config.oss["endpoint"],
        "FALCONEST_OSS_BUCKET": config.oss["default_bucket"],
        "FALCONEST_OSS_ACCESS_KEY_ID": config.oss["access_key_id"],
        "FALCONEST_OSS_ACCESS_KEY_SECRET": config.oss["access_key_secret"],
        "FALCONEST_OSS_SECURITY_TOKEN": config.oss["security_token"],
    }
    if config.mysql["ssl_mode"] == "required":
        values["FALCONEST_MYSQL_SSL_CA"] = config.mysql["ssl_ca"]
    for key, value in values.items():
        os.environ[key] = str(value)


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-submit-test-job")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--framework", required=True)
    parser.add_argument("--version")
    parser.add_argument("--mode", required=True)
    parser.add_argument("--tenant-id", default="protocol-verification")
    parser.add_argument("--idempotency-key", required=True)
    arguments = parser.parse_args()
    source = arguments.input.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    _apply_private_environment(arguments.config.resolve())
    result = create_distributed_job(
        temp_path=source,
        filename=source.name,
        sha256=sha256_file(source),
        size=source.stat().st_size,
        framework=arguments.framework,
        version=arguments.version,
        mode=arguments.mode,
        tenant_id=arguments.tenant_id,
        idempotency_key=arguments.idempotency_key,
    )
    result["input_media_type"] = (
        mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
