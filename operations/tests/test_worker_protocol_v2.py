from __future__ import annotations

from pathlib import Path

import pytest

from worker.config import load_config
from worker.db import ClaimedJob, QueueDatabase
from worker.service import ComputeWorker


ENVIRONMENT_KEYS = (
    "FALCONEST_WORKER_ID",
    "FALCONEST_MYSQL_HOST",
    "FALCONEST_MYSQL_PORT",
    "FALCONEST_MYSQL_DATABASE",
    "FALCONEST_MYSQL_USER",
    "FALCONEST_MYSQL_PASSWORD",
    "FALCONEST_MYSQL_SSL_MODE",
    "FALCONEST_MYSQL_SSL_CA",
    "FALCONEST_OSS_ENDPOINT",
    "FALCONEST_OSS_BUCKET",
    "FALCONEST_OSS_ACCESS_KEY_ID",
    "FALCONEST_OSS_ACCESS_KEY_SECRET",
    "FALCONEST_OSS_SECURITY_TOKEN",
)


def write_config(tmp_path: Path, *, options: str = "{}") -> Path:
    ca = tmp_path / "rds-ca.pem"
    ca.write_text("test-ca", encoding="utf-8")
    config = tmp_path / "worker.local.yaml"
    config.write_text(
        f"""
schema_version: "2.0"
worker:
  id: "test-gpu-01"
  enabled_profiles:
    - "mineru-3.4.4-hybrid-high"
  poll_interval_seconds: 60
  poll_jitter_seconds: 10
  heartbeat_seconds: 300
  lease_renew_seconds: 120
  lease_ttl_seconds: 600
  progress_min_interval_seconds: 60
  retry_delays_seconds: [60, 300, 900]
  local_work_root: "data/worker-test"
mysql:
  host: "rm-test.mysql.rds.aliyuncs.com"
  port: 3306
  database: "falconest_documents"
  user: "falconest_worker"
  password: "secret"
  ssl_mode: "required"
  ssl_ca: "{ca.as_posix()}"
  connect_timeout_seconds: 10
  read_timeout_seconds: 30
  write_timeout_seconds: 30
oss:
  endpoint: "https://oss-cn-hongkong.aliyuncs.com"
  bucket: "result-bucket"
  access_key_id: "key-id"
  access_key_secret: "key-secret"
  security_token: ""
  result_prefix: "documents"
  multipart_threshold_mb: 64
execution_options: {options}
""".strip(),
        encoding="utf-8",
    )
    return config


def test_protocol_v2_config_loads_from_single_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = load_config(write_config(tmp_path))
    assert config.schema_version == "2.0"
    assert config.worker_id == "test-gpu-01"
    assert config.enabled_profiles == ("mineru-3.4.4-hybrid-high",)
    assert config.output_protocol_version == "3.0.1"
    assert config.mysql["host"] == "rm-test.mysql.rds.aliyuncs.com"
    assert config.mysql["ssl_mode"] == "required"
    assert config.oss["default_bucket"] == "result-bucket"
    assert config.retry_delays_seconds == (60, 300, 900)


def test_environment_overrides_sensitive_yaml_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FALCONEST_MYSQL_PASSWORD", "environment-secret")
    monkeypatch.setenv("FALCONEST_OSS_ACCESS_KEY_SECRET", "environment-key")
    config = load_config(write_config(tmp_path))
    assert config.mysql["password"] == "environment-secret"
    assert config.oss["access_key_secret"] == "environment-key"


def test_required_ssl_passes_ca_and_hostname_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    config = load_config(write_config(tmp_path))
    captured: dict[str, object] = {}

    def fake_connect(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("worker.db.pymysql.connect", fake_connect)
    QueueDatabase(config).connect()
    assert captured["ssl"] == {
        "ca": str(config.mysql["ssl_ca"]),
        "check_hostname": True,
    }


def test_disabled_ssl_does_not_require_ca_or_pass_tls_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    path = write_config(tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('ssl_mode: "required"', 'ssl_mode: "disabled"').replace(
            f'  ssl_ca: "{(tmp_path / "rds-ca.pem").as_posix()}"',
            '  ssl_ca: ""',
        ),
        encoding="utf-8",
    )
    config = load_config(path)
    captured: dict[str, object] = {}

    def fake_connect(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("worker.db.pymysql.connect", fake_connect)
    QueueDatabase(config).connect()
    assert "ssl" not in captured
    assert captured["ssl_disabled"] is True


def claimed_job(**overrides: object) -> ClaimedJob:
    values: dict[str, object] = {
        "id": "job-1",
        "tenant_id": "tenant-1",
        "input_bucket": "input-bucket",
        "input_key": "documents/tenant-1/job-1/input/source.pdf",
        "input_etag": None,
        "input_sha256": None,
        "input_size_bytes": None,
        "profile_id": "mineru-3.4.4-hybrid-high",
        "profile_revision": 1,
        "profile_snapshot": {
            "profile_id": "mineru-3.4.4-hybrid-high",
            "framework": "mineru",
            "framework_version": "3.4.4",
            "mode": "hybrid-high",
            "output_protocol_version": "3.0.1",
        },
        "output_protocol_version": "3.0.1",
        "execution_options": {},
        "framework": "mineru",
        "framework_version": "3.4.4",
        "mode": "hybrid-high",
        "attempt_no": 1,
        "max_attempts": 3,
        "lease_token": "lease-1",
    }
    values.update(overrides)
    return ClaimedJob(**values)  # type: ignore[arg-type]


def test_profile_snapshot_must_match_claimed_job() -> None:
    ComputeWorker._validate_job_profile(claimed_job())
    with pytest.raises(ValueError, match="Profile id does not match"):
        ComputeWorker._validate_job_profile(
            claimed_job(profile_id="mineru-3.4.4-vlm-engine")
        )
    with pytest.raises(ValueError, match="Profile snapshot mismatch"):
        ComputeWorker._validate_job_profile(
            claimed_job(
                profile_snapshot={
                    "profile_id": "mineru-3.4.4-vlm-engine",
                    "framework": "mineru",
                    "framework_version": "3.4.4",
                    "mode": "vlm-engine",
                }
            )
        )


def test_arbitrary_execution_options_are_rejected() -> None:
    with pytest.raises(ValueError, match="empty execution_options"):
        ComputeWorker._validate_job_profile(
            claimed_job(execution_options={"command": "--unsafe"})
        )
