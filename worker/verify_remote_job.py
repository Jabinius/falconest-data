from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.admin_api.protocol_compat import parse_result_manifest
from pipeline.protocol import validate_document, validate_html
from pipeline.util import PROJECT_ROOT, sha256_file
from worker.config import load_config
from worker.db import QueueDatabase
from worker.oss_store import OssStore


EXPECTED_SUFFIXES = {
    "structured": "result/document.json",
    "markdown": "result/document.md",
    "plain_text": "result/document.txt",
    "preview_html": "result/document.html",
    "validation": "result/validation.json",
    "debug": "debug.zip",
}


def _utc_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    return datetime.fromtimestamp(float(value), UTC)


def verify(
    config_path: Path,
    job_id: str,
    report_root: Path,
) -> dict[str, Any]:
    config = load_config(config_path)
    database = QueueDatabase(config)
    with database.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT * FROM jobs WHERE id=%s", (job_id,))
        job = cursor.fetchone()
        if not job:
            raise RuntimeError(f"Job does not exist: {job_id}")
        cursor.execute(
            "SELECT * FROM job_attempts WHERE job_id=%s ORDER BY attempt_no",
            (job_id,),
        )
        attempts = cursor.fetchall()
        cursor.execute(
            "SELECT * FROM job_events WHERE job_id=%s ORDER BY id",
            (job_id,),
        )
        events = cursor.fetchall()
    bucket_name = str(job.get("result_bucket") or "")
    manifest_key = str(job.get("result_manifest_key") or "")
    if not bucket_name or not manifest_key:
        raise RuntimeError("Job has no published result manifest.")
    bucket = OssStore(config).bucket(bucket_name)
    output_dir = report_root / job_id
    evidence_dir = output_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    manifest_bytes = bucket.get_object(manifest_key).read()
    manifest_value = json.loads(manifest_bytes.decode("utf-8"))
    attempt_prefix = manifest_key.removesuffix("/result-manifest.json")
    manifest = parse_result_manifest(manifest_value, attempt_prefix)
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: Any) -> None:
        checks.append(
            {"name": name, "status": "PASS" if passed else "FAIL", "detail": detail}
        )

    check(
        "strict_manifest_3_0_1",
        manifest["compatibility"]["mode"] == "strict",
        manifest["compatibility"],
    )
    check(
        "job_protocol_handshake",
        str(job.get("output_protocol_version")) == "3.0.1",
        str(job.get("output_protocol_version")),
    )
    check(
        "terminal_status",
        str(job.get("status")) in {"SUCCEEDED", "NEEDS_REVIEW"},
        str(job.get("status")),
    )
    artifacts = manifest["artifacts"]
    check("six_manifest_artifacts", len(artifacts) == 6, len(artifacts))
    remote_times: list[tuple[str, datetime]] = []
    local_by_role: dict[str, Path] = {}
    for artifact in artifacts:
        role = str(artifact["role"])
        key = str(artifact["key"])
        head = bucket.head_object(key)
        target = evidence_dir / str(artifact["name"])
        bucket.get_object_to_file(key, str(target))
        local_by_role[role] = target
        expected_suffix = EXPECTED_SUFFIXES[role]
        passed = (
            key.endswith(expected_suffix)
            and target.stat().st_size == int(artifact["size_bytes"])
            and target.stat().st_size == int(head.content_length)
            and sha256_file(target) == artifact["sha256"]
        )
        check(
            f"artifact_{role}",
            passed,
            {
                "key": key,
                "size_bytes": target.stat().st_size,
                "sha256": sha256_file(target),
            },
        )
        remote_times.append((role, _utc_time(head.last_modified)))
    manifest_head = bucket.head_object(manifest_key)
    manifest_time = _utc_time(manifest_head.last_modified)
    check(
        "manifest_uploaded_last",
        all(manifest_time >= timestamp for _, timestamp in remote_times),
        {
            "manifest": manifest_time.isoformat(),
            "artifacts": {
                role: timestamp.isoformat() for role, timestamp in remote_times
            },
        },
    )
    check(
        "seven_fixed_objects",
        len(artifacts) + 1 == 7,
        [artifact["key"] for artifact in artifacts] + [manifest_key],
    )
    document = json.loads(
        local_by_role["structured"].read_text(encoding="utf-8")
    )
    validate_document(document)
    html_value = local_by_role["preview_html"].read_text(
        encoding="utf-8", errors="replace"
    )
    validate_html(document, html_value)
    block_count = len(document["blocks"])
    check(
        "html_block_traceability",
        html_value.count("data-block-id=") == block_count,
        {
            "blocks": block_count,
            "data_block_ids": html_value.count("data-block-id="),
            "data_asset_refs": html_value.count("data-asset-ref="),
        },
    )
    check(
        "worker_attempt_protocol",
        bool(attempts)
        and all(
            str(attempt.get("output_protocol_version")) == "3.0.1"
            for attempt in attempts
        ),
        [
            {
                "attempt_no": attempt.get("attempt_no"),
                "status": attempt.get("status"),
                "output_protocol_version": attempt.get(
                    "output_protocol_version"
                ),
            }
            for attempt in attempts
        ],
    )
    failed = sum(item["status"] == "FAIL" for item in checks)
    report = {
        "schema_version": "3.0.1",
        "generated_at": datetime.now(UTC).isoformat(),
        "job_id": job_id,
        "source": {
            "file_name": job.get("original_file_name"),
            "sha256": job.get("input_sha256"),
        },
        "result": {
            "status": "PASS" if failed == 0 else "FAIL",
            "failed_checks": failed,
            "manifest_key": manifest_key,
        },
        "document": {
            "schema_version": document["schema_version"],
            "page_count": document["source"]["page_count"],
            "block_count": block_count,
            "block_types": sorted({block["type"] for block in document["blocks"]}),
            "null_confidence_count": sum(
                block["confidence"] is None for block in document["blocks"]
            ),
        },
        "checks": checks,
        "events": [
            {
                "event_type": event.get("event_type"),
                "from_status": event.get("from_status"),
                "to_status": event.get("to_status"),
                "created_at": str(event.get("created_at")),
            }
            for event in events
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    markdown = [
        f"# Protocol 3.0.1 remote verification: {job_id}",
        "",
        f"- Result: **{report['result']['status']}**",
        f"- Source: `{report['source']['file_name']}`",
        f"- Pages / blocks: {report['document']['page_count']} / {block_count}",
        f"- Manifest: `{manifest_key}`",
        "",
        "## Checks",
        "",
        "| Check | Status |",
        "|---|---|",
        *[
            f"| `{item['name']}` | {item['status']} |"
            for item in checks
        ],
        "",
    ]
    (output_dir / "report.md").write_text(
        "\n".join(markdown), encoding="utf-8", newline="\n"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-verify-remote-job")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    parser.add_argument("--job-id", required=True)
    parser.add_argument(
        "--report-root",
        type=Path,
        default=PROJECT_ROOT / "benchmarks" / "validation" / "reports" / "protocol-3.0.1-rollout",
    )
    arguments = parser.parse_args()
    report = verify(
        arguments.config.resolve(),
        arguments.job_id,
        arguments.report_root.resolve(),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report["result"]["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
