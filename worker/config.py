from __future__ import annotations

import os
import socket
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml

from pipeline.util import PROJECT_ROOT
from pipeline.protocol import OUTPUT_PROTOCOL_VERSION


def _value(
    raw: dict[str, object],
    section: str,
    key: str,
    environment_name: str,
    *,
    default: object | None = None,
    required: bool = False,
) -> object:
    environment_value = os.environ.get(environment_name)
    if environment_value not in (None, ""):
        return environment_value
    section_value = raw.get(section, {})
    if isinstance(section_value, dict):
        value = section_value.get(key, default)
    else:
        value = default
    if required and (
        value in (None, "")
        or (isinstance(value, str) and value.strip().upper().startswith("CHANGE_ME"))
    ):
        raise RuntimeError(
            f"Missing required setting: {section}.{key} "
            f"(or environment variable {environment_name})"
        )
    return value


@dataclass(frozen=True)
class WorkerConfig:
    schema_version: str
    poll_interval_seconds: int
    poll_jitter_seconds: int
    worker_heartbeat_seconds: int
    lease_renew_seconds: int
    lease_ttl_seconds: int
    progress_min_interval_seconds: int
    local_work_root: Path
    result_prefix: str
    worker_id: str
    instance_id: str
    hostname: str
    enabled_profiles: tuple[str, ...]
    output_protocol_version: str
    retry_delays_seconds: tuple[int, ...]
    mysql: dict[str, object]
    oss: dict[str, str]


def load_config(path: Path) -> WorkerConfig:
    if not path.is_file():
        raise RuntimeError(f"Worker config does not exist: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError(f"Worker config must be a YAML object: {path}")
    schema_version = str(raw.get("schema_version", "1.0"))
    worker_section = raw.get("worker", {})
    if not isinstance(worker_section, dict):
        worker_section = {}

    def worker_setting(name: str, legacy_name: str, default: object) -> object:
        if name in worker_section:
            return worker_section[name]
        return raw.get(legacy_name, default)

    worker_id = str(
        os.environ.get("FALCONEST_WORKER_ID")
        or worker_section.get("id")
        or f"{socket.gethostname()}-gpu0"
    )
    enabled_profiles_value = worker_section.get("enabled_profiles", [])
    if not isinstance(enabled_profiles_value, list):
        raise RuntimeError("worker.enabled_profiles must be a YAML list.")
    enabled_profiles = tuple(
        str(item).strip() for item in enabled_profiles_value if str(item).strip()
    )
    output_protocol_version = str(
        os.environ.get("FALCONEST_OUTPUT_PROTOCOL_VERSION")
        or worker_section.get("output_protocol_version")
        or OUTPUT_PROTOCOL_VERSION
    ).strip()
    if output_protocol_version != OUTPUT_PROTOCOL_VERSION:
        raise RuntimeError(
            "This Worker build only supports output protocol "
            f"{OUTPUT_PROTOCOL_VERSION}; configured {output_protocol_version!r}."
        )
    if schema_version.startswith("2") and not enabled_profiles:
        raise RuntimeError(
            "worker.enabled_profiles must list at least one 2.0 execution profile."
        )

    mysql = {
        "host": str(
            _value(
                raw,
                "mysql",
                "host",
                "FALCONEST_MYSQL_HOST",
                required=True,
            )
        ),
        "port": int(
            _value(
                raw,
                "mysql",
                "port",
                "FALCONEST_MYSQL_PORT",
                default=3306,
            )
        ),
        "database": str(
            _value(
                raw,
                "mysql",
                "database",
                "FALCONEST_MYSQL_DATABASE",
                default="falconest_documents",
            )
        ),
        "user": str(
            _value(
                raw,
                "mysql",
                "user",
                "FALCONEST_MYSQL_USER",
                required=True,
            )
        ),
        "password": str(
            _value(
                raw,
                "mysql",
                "password",
                "FALCONEST_MYSQL_PASSWORD",
                required=True,
            )
        ),
        "ssl_mode": str(
            _value(
                raw,
                "mysql",
                "ssl_mode",
                "FALCONEST_MYSQL_SSL_MODE",
                default="required",
            )
        ).strip().lower(),
        "ssl_ca": str(
            _value(
                raw,
                "mysql",
                "ssl_ca",
                "FALCONEST_MYSQL_SSL_CA",
                default="",
            )
        ),
        "connect_timeout": int(raw["mysql"]["connect_timeout_seconds"]),
        "read_timeout": int(raw["mysql"]["read_timeout_seconds"]),
        "write_timeout": int(raw["mysql"]["write_timeout_seconds"]),
    }
    oss = {
        "endpoint": str(
            _value(
                raw,
                "oss",
                "endpoint",
                "FALCONEST_OSS_ENDPOINT",
                required=True,
            )
        ),
        "default_bucket": str(
            _value(
                raw,
                "oss",
                "bucket",
                "FALCONEST_OSS_BUCKET",
                required=True,
            )
        ),
        "access_key_id": str(
            _value(
                raw,
                "oss",
                "access_key_id",
                "FALCONEST_OSS_ACCESS_KEY_ID",
                required=True,
            )
        ),
        "access_key_secret": str(
            _value(
                raw,
                "oss",
                "access_key_secret",
                "FALCONEST_OSS_ACCESS_KEY_SECRET",
                required=True,
            )
        ),
        "security_token": str(
            _value(
                raw,
                "oss",
                "security_token",
                "FALCONEST_OSS_SECURITY_TOKEN",
                default="",
            )
        ),
    }
    if mysql["ssl_mode"] not in {"required", "disabled"}:
        raise RuntimeError("mysql.ssl_mode must be either 'required' or 'disabled'.")
    if mysql["ssl_mode"] == "required":
        if not mysql["ssl_ca"]:
            raise RuntimeError(
                "mysql.ssl_ca is required when mysql.ssl_mode is 'required'."
            )
        ssl_ca = Path(str(mysql["ssl_ca"])).expanduser()
        if not ssl_ca.is_absolute():
            ssl_ca = (PROJECT_ROOT / ssl_ca).resolve()
        if not ssl_ca.is_file():
            raise RuntimeError(f"MySQL SSL CA file does not exist: {ssl_ca}")
        mysql["ssl_ca"] = str(ssl_ca)

    local_work_root = Path(
        str(worker_setting("local_work_root", "local_work_root", "data/worker"))
    )
    if not local_work_root.is_absolute():
        local_work_root = PROJECT_ROOT / local_work_root

    retry_delays_value = worker_setting(
        "retry_delays_seconds",
        "retry_delays_seconds",
        [60, 300, 900],
    )
    if not isinstance(retry_delays_value, list) or not retry_delays_value:
        raise RuntimeError("worker.retry_delays_seconds must be a non-empty YAML list.")

    return WorkerConfig(
        schema_version=schema_version,
        poll_interval_seconds=int(
            worker_setting("poll_interval_seconds", "poll_interval_seconds", 60)
        ),
        poll_jitter_seconds=int(
            worker_setting("poll_jitter_seconds", "poll_jitter_seconds", 10)
        ),
        worker_heartbeat_seconds=int(
            worker_setting("heartbeat_seconds", "worker_heartbeat_seconds", 300)
        ),
        lease_renew_seconds=int(
            worker_setting("lease_renew_seconds", "lease_renew_seconds", 120)
        ),
        lease_ttl_seconds=int(
            worker_setting("lease_ttl_seconds", "lease_ttl_seconds", 600)
        ),
        progress_min_interval_seconds=int(
            worker_setting(
                "progress_min_interval_seconds",
                "progress_min_interval_seconds",
                60,
            )
        ),
        local_work_root=local_work_root.resolve(),
        result_prefix=raw["oss"]["result_prefix"].strip("/"),
        worker_id=worker_id,
        instance_id=str(uuid.uuid4()),
        hostname=socket.gethostname(),
        enabled_profiles=enabled_profiles,
        output_protocol_version=output_protocol_version,
        retry_delays_seconds=tuple(int(value) for value in retry_delays_value),
        mysql=mysql,
        oss=oss,
    )
