from __future__ import annotations

import json
import platform
import random
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pypdfium2 as pdfium

from pipeline.capabilities import make_profile_id, worker_profiles
from pipeline.protocol import (
    OUTPUT_PROTOCOL_VERSION,
    ProtocolValidationError,
    verify_protocol_cache,
)
from pipeline.util import PROJECT_ROOT
from worker.config import WorkerConfig
from worker.db import ClaimedJob, QueueDatabase
from worker.oss_store import OssStore


class RetryableStageError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ComputeWorker:
    def __init__(self, config: WorkerConfig):
        self.config = config
        self.db = QueueDatabase(config)
        self.oss = OssStore(config)
        self.stop_event = threading.Event()
        self.current_job: ClaimedJob | None = None
        self.supported_profile_ids: tuple[str, ...] = ()

    def capabilities(self) -> dict[str, object]:
        configured = set(self.config.enabled_profiles)
        checked_at = datetime.now(UTC).isoformat()
        profiles = worker_profiles(configured)
        for detail in profiles.values():
            detail["doctor_checked_at"] = checked_at
            # Keep the original manifest field consumed by the operations UI.
            if detail.get("framework") and detail.get("framework_version"):
                detail["manifest"] = (
                    f"pipeline/frameworks/{detail['framework']}/versions/"
                    f"{detail['framework_version']}/manifest.json"
                )

        gpu = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        gpu_line = gpu.stdout.strip().splitlines()[0] if gpu.stdout.strip() else ""
        gpu_values = [item.strip() for item in gpu_line.split(",")]
        return {
            "schema_version": "2.0",
            "output_protocol_versions": [self.config.output_protocol_version],
            "profiles": profiles,
            "gpu": {
                "vendor": "nvidia" if gpu.returncode == 0 else None,
                "name": gpu_values[0] if len(gpu_values) >= 1 else None,
                "vram_total_mib": (
                    int(float(gpu_values[1])) if len(gpu_values) >= 2 else None
                ),
                "driver": gpu_values[2] if len(gpu_values) >= 3 else None,
            },
            "runtime": {
                "os": platform.system().lower(),
                "python": platform.python_version(),
                "worker_version": "0.4.0",
            },
            "offline_recognition": True,
        }

    def check(self) -> dict[str, object]:
        protocol = verify_protocol_cache()
        database = self.db.check_protocol_v2()
        capabilities = self.capabilities()
        profiles = capabilities["profiles"]
        assert isinstance(profiles, dict)
        local_ready = tuple(
            profile_id
            for profile_id, detail in profiles.items()
            if isinstance(detail, dict) and detail.get("ready") is True
        )
        database_enabled = self.db.enabled_profile_ids(local_ready)
        return {
            "ok": bool(database_enabled),
            "protocol": "2.0",
            "worker_id": self.config.worker_id,
            "instance_id": self.config.instance_id,
            "database": database,
            "configured_profiles": list(self.config.enabled_profiles),
            "local_ready_profiles": list(local_ready),
            "database_enabled_profiles": list(database_enabled),
            "capabilities": capabilities,
            "output_protocol": protocol,
            "warnings": (
                []
                if database_enabled
                else ["No locally ready profile is enabled in the website database."]
            ),
        }

    def _worker_heartbeat_loop(self) -> None:
        while not self.stop_event.wait(self.config.worker_heartbeat_seconds):
            self.db.heartbeat_worker(self.current_job.id if self.current_job else None)

    def _lease_loop(self, job: ClaimedJob, lease_stop: threading.Event) -> None:
        while not lease_stop.wait(self.config.lease_renew_seconds):
            if not self.db.renew_lease(job):
                lease_stop.set()
                return

    @staticmethod
    def _page_count(source: Path) -> int:
        if source.suffix.lower() != ".pdf":
            return 1
        document = pdfium.PdfDocument(str(source))
        try:
            return max(1, len(document))
        finally:
            document.close()

    @staticmethod
    def _completed_pages(runs_dir: Path, page_total: int) -> int:
        indexes: set[int] = set()

        def collect(value: object) -> None:
            if isinstance(value, list):
                for item in value:
                    collect(item)
            elif isinstance(value, dict):
                for key, item in value.items():
                    if key in {"page", "page_idx", "page_index", "page_no"}:
                        try:
                            indexes.add(int(item))
                        except (TypeError, ValueError):
                            pass
                    elif isinstance(item, (dict, list)):
                        collect(item)

        for path in runs_dir.rglob("*.json"):
            if path.name in {"run.json", "report.json", "katex.json", "formulas.json"}:
                continue
            try:
                collect(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
        return min(page_total, len(indexes))

    def _run_conversion(
        self,
        job: ClaimedJob,
        command: list[str],
        job_root: Path,
        runs_dir: Path,
        page_total: int,
        lease_stop: threading.Event,
    ) -> None:
        log_path = job_root / "worker-convert.log"
        next_progress = time.monotonic() + self.config.progress_min_interval_seconds
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                command,
                cwd=PROJECT_ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            while process.poll() is None:
                if lease_stop.wait(5):
                    process.terminate()
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    raise RuntimeError("Lease was lost; local recognition was stopped.")
                if time.monotonic() >= next_progress:
                    page_done = self._completed_pages(runs_dir, page_total)
                    percent = 10 + (70 * page_done / page_total)
                    self.db.progress(
                        job,
                        "RUNNING",
                        percent,
                        page_done=page_done,
                        page_total=page_total,
                        message=f"正在识别页面 {page_done}/{page_total}",
                    )
                    next_progress = (
                        time.monotonic() + self.config.progress_min_interval_seconds
                    )
            if process.returncode:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-8000:]
                raise RuntimeError(tail)

    def run_forever(self, once: bool = False) -> None:
        self.config.local_work_root.mkdir(parents=True, exist_ok=True)
        check = self.check()
        if not check["ok"]:
            raise RuntimeError("; ".join(check["warnings"]))
        self.supported_profile_ids = tuple(check["database_enabled_profiles"])
        self.db.register_worker(check["capabilities"])
        heartbeat = threading.Thread(target=self._worker_heartbeat_loop, daemon=True)
        heartbeat.start()
        while not self.stop_event.is_set():
            job = self.db.claim(self.supported_profile_ids)
            if job:
                self.current_job = job
                try:
                    self.process(job)
                finally:
                    self.current_job = None
                    self.db.heartbeat_worker(None)
            if once:
                return
            wait = self.config.poll_interval_seconds + random.uniform(
                0, self.config.poll_jitter_seconds
            )
            self.stop_event.wait(wait)

    def process(self, job: ClaimedJob) -> None:
        job_root = self.config.local_work_root / job.id / f"attempt-{job.attempt_no}"
        resolved_work_root = self.config.local_work_root.resolve()
        resolved_job_root = job_root.resolve()
        if resolved_work_root not in resolved_job_root.parents:
            raise RuntimeError(f"Refusing unsafe worker directory: {resolved_job_root}")
        if job_root.exists():
            shutil.rmtree(job_root)
        input_dir = job_root / "input"
        runs_dir = job_root / "runs"
        input_name = Path(job.input_key).name or "source.pdf"
        source = input_dir / input_name
        lease_stop = threading.Event()
        renewal = threading.Thread(
            target=self._lease_loop, args=(job, lease_stop), daemon=True
        )
        renewal.start()
        try:
            self._validate_job_profile(job)
            if (
                job.input_size_bytes is not None
                and job.input_size_bytes > 314_572_800
            ):
                raise ValueError("Input exceeds the 300 MiB protocol limit.")
            self.db.progress(
                job,
                "DOWNLOADING",
                5,
                message="正在从 OSS 下载并校验输入文件",
            )
            try:
                self.oss.download_input(job, source)
            except ValueError:
                raise
            except Exception as exc:
                raise RetryableStageError(
                    "OSS_DOWNLOAD_ERROR", f"{type(exc).__name__}: {exc}"
                ) from exc
            self.db.progress(
                job,
                "PREPARING",
                12,
                message="正在准备离线识别环境",
            )
            page_total = self._page_count(source)
            self.db.progress(
                job,
                "RUNNING",
                20,
                page_done=0,
                page_total=page_total,
                message=f"开始处理，共 {page_total} 页",
            )
            command = [
                sys.executable,
                "-m",
                "pipeline.cli",
                "convert",
                "--framework",
                job.framework,
                "--mode",
                job.mode,
                "--input",
                str(source),
                "--output-root",
                str(runs_dir),
                "--run-id",
                f"job-{job.id}-attempt-{job.attempt_no}",
            ]
            if job.framework_version:
                command.extend(["--version", job.framework_version])
            self._run_conversion(
                job, command, job_root, runs_dir, page_total, lease_stop
            )
            if lease_stop.is_set() or not self.db.is_current_lease(job):
                raise RuntimeError("Lease was lost during recognition; result is fenced.")
            self.db.progress(
                job,
                "RUNNING",
                82,
                page_done=page_total,
                page_total=page_total,
                message="识别完成，正在生成统一文档结构",
            )
            run_dir = runs_dir / f"job-{job.id}-attempt-{job.attempt_no}"
            self.db.progress(
                job,
                "VALIDATING",
                90,
                message="正在校验结构、公式和发布产物",
            )
            report = json.loads(
                (run_dir / "validation" / "report.json").read_text(encoding="utf-8")
            )
            needs_review = int(report["summary"].get("fail", 0)) > 0
            self.db.progress(
                job,
                "UPLOADING",
                95,
                message="正在上传统一结果并校验 OSS 对象",
            )
            if not self.db.is_current_lease(job):
                raise RuntimeError("Lease was lost before upload; result is fenced.")
            destination_bucket = self.config.oss["default_bucket"]
            try:
                manifest_key, manifest = self.oss.upload_attempt(
                    job, run_dir, destination_bucket
                )
            except ProtocolValidationError:
                raise
            except Exception as exc:
                raise RetryableStageError(
                    "OSS_UPLOAD_ERROR", f"{type(exc).__name__}: {exc}"
                ) from exc
            if not self.db.is_current_lease(job):
                raise RuntimeError("Lease was lost after upload; completion is fenced.")
            self.db.complete(
                job,
                destination_bucket,
                manifest_key,
                {"validation": report["summary"], "artifact_count": len(manifest["artifacts"])},
                needs_review=needs_review,
            )
        except ProtocolValidationError as exc:
            self.db.fail(
                job,
                "OUTPUT_SCHEMA_INVALID",
                str(exc),
                retryable=False,
            )
        except ValueError as exc:
            self.db.fail(job, "INVALID_INPUT_OR_OUTPUT", str(exc), retryable=False)
        except RetryableStageError as exc:
            self.db.fail(job, exc.code, str(exc), retryable=True)
        except Exception as exc:
            self.db.fail(job, "WORKER_ERROR", f"{type(exc).__name__}: {exc}", retryable=True)
        finally:
            lease_stop.set()

    @staticmethod
    def _validate_job_profile(job: ClaimedJob) -> None:
        try:
            canonical_profile_id = make_profile_id(
                job.framework, job.framework_version, job.mode
            )
        except ValueError as exc:
            raise ValueError(f"Invalid execution profile: {exc}") from exc
        if job.profile_id != canonical_profile_id:
            raise ValueError(
                "Profile id does not match framework/version/mode: "
                f"{job.profile_id!r} != {canonical_profile_id!r}"
            )
        expected = {
            "profile_id": job.profile_id,
            "framework": job.framework,
            "framework_version": job.framework_version,
            "mode": job.mode,
            "output_protocol_version": OUTPUT_PROTOCOL_VERSION,
        }
        for key, value in expected.items():
            snapshot_value = job.profile_snapshot.get(key)
            if snapshot_value is not None and str(snapshot_value) != str(value):
                raise ValueError(
                    f"Profile snapshot mismatch for {key}: "
                    f"job={value!r}, snapshot={snapshot_value!r}"
                )
        if job.execution_options:
            raise ValueError(
                "This Worker version only accepts the empty execution_options "
                "object defined by the current stable profiles."
            )
        if job.output_protocol_version != OUTPUT_PROTOCOL_VERSION:
            raise ValueError(
                "Unsupported output protocol version: "
                f"{job.output_protocol_version}; expected {OUTPUT_PROTOCOL_VERSION}"
            )
