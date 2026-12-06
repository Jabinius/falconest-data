from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.admin_api.protocol_compat import parse_document, parse_result_manifest
from pipeline.util import PROJECT_ROOT
from worker.config import load_config
from worker.db import QueueDatabase
from worker.oss_store import OssStore


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def verify(config_path: Path, job_ids: list[str], output_dir: Path) -> dict[str, Any]:
    config = load_config(config_path)
    database = QueueDatabase(config)
    store = OssStore(config)
    results = []
    for job_id in job_ids:
        with database.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT * FROM jobs WHERE id=%s", (job_id,))
            job = cursor.fetchone()
        if not job:
            results.append({"job_id": job_id, "status": "FAIL", "error": "missing"})
            continue
        bucket = store.bucket(str(job["result_bucket"]))
        manifest_key = str(job["result_manifest_key"])
        raw_manifest = bucket.get_object(manifest_key).read()
        manifest = parse_result_manifest(json.loads(raw_manifest.decode("utf-8")))
        checks: list[dict[str, Any]] = []

        def check(name: str, passed: bool, detail: Any) -> None:
            checks.append(
                {
                    "name": name,
                    "status": "PASS" if passed else "FAIL",
                    "detail": detail,
                }
            )

        check(
            "legacy_read_only_mode",
            manifest["compatibility"]["mode"] == "legacy-read-only",
            manifest["compatibility"],
        )
        by_role = {
            str(artifact["role"]): artifact
            for artifact in manifest.get("artifacts", [])
            if isinstance(artifact, dict)
        }
        check(
            "legacy_debug_mapping",
            by_role.get("debug", {}).get("legacy_role") == "debug_archive",
            by_role.get("debug"),
        )
        values: dict[str, bytes] = {}
        for role, artifact in by_role.items():
            key = str(artifact["key"])
            body = bucket.get_object(key).read()
            values[role] = body
            expected_sha = str(artifact.get("sha256") or "")
            expected_size = int(artifact.get("size_bytes") or len(body))
            check(
                f"artifact_{role}",
                len(body) == expected_size
                and (not expected_sha or _sha256(body) == expected_sha),
                {"key": key, "size_bytes": len(body), "sha256": _sha256(body)},
            )
        document_value = json.loads(values["structured"].decode("utf-8"))
        display_document = parse_document(document_value)
        check(
            "legacy_document_pages_adapter",
            display_document["compatibility"]["mode"] == "legacy-read-only"
            and len(display_document["blocks"]) > 0,
            {
                "source_schema": document_value.get("schema_version"),
                "blocks": len(display_document["blocks"]),
            },
        )
        check(
            "legacy_preview_copy_download",
            bool(values.get("preview_html"))
            and bool(values.get("plain_text"))
            and bool(values.get("debug")),
            {
                "preview_html_bytes": len(values.get("preview_html", b"")),
                "plain_text_bytes": len(values.get("plain_text", b"")),
                "debug_zip_bytes": len(values.get("debug", b"")),
            },
        )
        failed = sum(item["status"] == "FAIL" for item in checks)
        results.append(
            {
                "job_id": job_id,
                "status": "PASS" if failed == 0 else "FAIL",
                "manifest_key": manifest_key,
                "checks": checks,
            }
        )
    report = {
        "schema_version": "3.0.1-legacy-compat",
        "generated_at": datetime.now(UTC).isoformat(),
        "status": (
            "PASS" if all(result["status"] == "PASS" for result in results) else "FAIL"
        ),
        "results": results,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    markdown = [
        "# Protocol 3.0 legacy compatibility",
        "",
        f"- Overall: **{report['status']}**",
        "",
        "| Job | Status |",
        "|---|---|",
        *[
            f"| `{result['job_id']}` | {result['status']} |"
            for result in results
        ],
        "",
    ]
    (output_dir / "report.md").write_text(
        "\n".join(markdown), encoding="utf-8", newline="\n"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-verify-legacy-results")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    parser.add_argument("--job-id", action="append", required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            PROJECT_ROOT
            / "benchmarks"
            / "validation"
            / "reports"
            / "protocol-3.0.1-legacy-compat"
        ),
    )
    arguments = parser.parse_args()
    report = verify(
        arguments.config.resolve(),
        arguments.job_id,
        arguments.output.resolve(),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
