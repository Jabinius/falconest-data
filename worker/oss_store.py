from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import oss2

from pipeline.util import sha256_file
from pipeline.protocol import (
    OUTPUT_PROTOCOL_VERSION,
    validate_document,
    validate_html,
    validate_manifest,
)
from worker.config import WorkerConfig
from worker.db import ClaimedJob
from worker.publication import build_publication


class OssStore:
    def __init__(self, config: WorkerConfig):
        self.config = config
        if config.oss["security_token"]:
            self.auth = oss2.StsAuth(
                config.oss["access_key_id"],
                config.oss["access_key_secret"],
                config.oss["security_token"],
            )
        else:
            self.auth = oss2.Auth(
                config.oss["access_key_id"], config.oss["access_key_secret"]
            )

    def bucket(self, name: str):
        return oss2.Bucket(self.auth, self.config.oss["endpoint"], name)

    @staticmethod
    def remote_relative(local_relative: str) -> str:
        normalized_files = {
            "run.json",
            "document.json",
            "document.md",
            "document.html",
        }
        if local_relative in normalized_files:
            return f"normalized/{local_relative}"
        if local_relative.startswith(("raw/", "assets/", "validation/")):
            return local_relative
        if local_relative.startswith("logs/"):
            return f"raw/{local_relative}"
        return f"normalized/{local_relative}"

    def download_input(self, job: ClaimedJob, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        bucket = self.bucket(job.input_bucket)
        metadata = bucket.head_object(job.input_key)
        if (
            job.input_size_bytes is not None
            and int(metadata.content_length) != job.input_size_bytes
        ):
            raise ValueError("OSS input size no longer matches the submitted job.")
        if int(metadata.content_length) > 314_572_800:
            raise ValueError("OSS input exceeds the 300 MiB protocol limit.")
        if job.input_etag and metadata.etag.strip('"') != job.input_etag.strip('"'):
            raise ValueError("OSS ETag no longer matches the submitted job.")
        oss2.resumable_download(bucket, job.input_key, str(target))
        if job.input_sha256 and sha256_file(target).lower() != job.input_sha256.lower():
            raise ValueError("Downloaded input SHA-256 does not match the job.")

    def upload_attempt(
        self, job: ClaimedJob, run_dir: Path, destination_bucket: str
    ) -> tuple[str, dict[str, Any]]:
        bucket = self.bucket(destination_bucket)
        prefix = (
            f"{self.config.result_prefix}/{job.tenant_id}/{job.id}/"
            f"attempts/{job.attempt_no}"
        )
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        document = json.loads(
            (run_dir / "document.json").read_text(encoding="utf-8")
        )
        validation = json.loads(
            (run_dir / "validation" / "report.json").read_text(encoding="utf-8")
        )
        validate_document(document)
        artifacts = []
        with tempfile.TemporaryDirectory(prefix="falconest-publication-") as temp:
            publication = build_publication(run_dir, Path(temp))
            preview_path = next(
                item.path for item in publication if item.role == "preview_html"
            )
            validate_html(
                document,
                preview_path.read_text(encoding="utf-8", errors="replace"),
            )
            for item in publication:
                key = f"{prefix}/{item.oss_relative_key}"
                result = oss2.resumable_upload(bucket, key, str(item.path))
                head = bucket.head_object(key)
                if head.content_length != item.path.stat().st_size:
                    raise RuntimeError(
                        f"OSS artifact size verification failed: {item.role}"
                    )
                artifacts.append(
                    {
                        "role": item.role,
                        "name": item.name,
                        "key": key,
                        "media_type": item.media_type,
                        "size_bytes": item.path.stat().st_size,
                        "sha256": sha256_file(item.path),
                        "etag": result.etag,
                    }
                )
        entrypoints = {
            item["role"]: item["key"]
            for item in artifacts
            if item["role"] != "debug"
        }
        page_count = document.get("source", {}).get("page_count")
        validation_summary = validation.get("summary", {})
        manifest = {
            "schema_version": OUTPUT_PROTOCOL_VERSION,
            "contract": "falconest-unified-document",
            "job_id": job.id,
            "tenant_id": job.tenant_id,
            "attempt_no": job.attempt_no,
            "input": {
                "bucket": job.input_bucket,
                "key": job.input_key,
                "sha256": run["source_sha256"],
            },
            "profile": {
                "profile_id": job.profile_id,
                "profile_revision": job.profile_revision,
                "framework": run["framework"],
                "framework_version": run["version"],
                "mode": run["mode"],
                "execution_options": job.execution_options,
                "output_protocol_version": job.output_protocol_version,
            },
            "result": {
                "status": (
                    "NEEDS_REVIEW"
                    if int(validation_summary.get("fail", 0)) > 0
                    else "SUCCEEDED"
                ),
                "page_count": page_count,
                "validation": validation_summary,
            },
            "entrypoints": entrypoints,
            "artifacts": artifacts,
            "runtime": {
                "worker_id": self.config.worker_id,
                "worker_version": "0.4.0",
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "elapsed_seconds": run.get("elapsed_seconds"),
            },
            "created_at": datetime.now(
                timezone(timedelta(hours=8))
            ).isoformat(),
        }
        validate_manifest(manifest, prefix)
        manifest_key = f"{prefix}/result-manifest.json"
        body = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        bucket.put_object(manifest_key, body)
        head = bucket.head_object(manifest_key)
        if head.content_length != len(body):
            raise RuntimeError("OSS result manifest size verification failed.")
        return manifest_key, manifest
