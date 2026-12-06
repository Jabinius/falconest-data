from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pymysql
from pymysql.cursors import DictCursor

from worker.config import WorkerConfig
from pipeline.protocol import OUTPUT_PROTOCOL_VERSION


ACTIVE_STATUSES = (
    "CLAIMED",
    "DOWNLOADING",
    "PREPARING",
    "RUNNING",
    "VALIDATING",
    "UPLOADING",
)

UTC_PLUS_8 = timezone(timedelta(hours=8))


def utc8_now() -> datetime:
    """Return a naive DATETIME value whose wall clock is explicitly UTC+8."""
    return datetime.now(UTC_PLUS_8).replace(tzinfo=None)


@dataclass
class ClaimedJob:
    id: str
    tenant_id: str
    input_bucket: str
    input_key: str
    input_etag: str | None
    input_sha256: str | None
    input_size_bytes: int | None
    profile_id: str
    profile_revision: int
    profile_snapshot: dict[str, Any]
    execution_options: dict[str, Any]
    framework: str
    framework_version: str
    mode: str
    attempt_no: int
    max_attempts: int
    lease_token: str
    output_protocol_version: str


class QueueDatabase:
    def __init__(self, config: WorkerConfig):
        self.config = config

    def connect(self):
        mysql = self.config.mysql
        connection_options = {
            "host": str(mysql["host"]),
            "port": int(mysql["port"]),
            "user": str(mysql["user"]),
            "password": str(mysql["password"]),
            "database": str(mysql["database"]),
            "charset": "utf8mb4",
            "autocommit": False,
            "cursorclass": DictCursor,
            "connect_timeout": int(mysql["connect_timeout"]),
            "read_timeout": int(mysql["read_timeout"]),
            "write_timeout": int(mysql["write_timeout"]),
        }
        if mysql["ssl_mode"] == "required":
            connection_options["ssl"] = {
                "ca": str(mysql["ssl_ca"]),
                "check_hostname": True,
            }
        else:
            connection_options["ssl_disabled"] = True
        return pymysql.connect(**connection_options)

    def check_protocol_v2(self) -> dict[str, Any]:
        required_columns = {
            "jobs": {
                "profile_id",
                "profile_revision",
                "profile_snapshot",
                "execution_options",
                "output_protocol_version",
            },
            "job_attempts": {"profile_id", "output_protocol_version"},
            "execution_profiles": {"output_protocol_version"},
        }
        with self.connect() as conn, conn.cursor() as cursor:
            cursor.execute("SELECT VERSION() AS version, UTC_TIMESTAMP(6) AS server_time")
            server = cursor.fetchone()
            cursor.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
            ssl_status = cursor.fetchone() or {}
            cursor.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema=%s
                  AND table_name IN ('jobs','job_attempts','execution_profiles')
                """,
                (self.config.mysql["database"],),
            )
            rows = cursor.fetchall()
            present: dict[str, set[str]] = {}
            for row in rows:
                table_name = row.get("table_name") or row.get("TABLE_NAME")
                column_name = row.get("column_name") or row.get("COLUMN_NAME")
                if table_name and column_name:
                    present.setdefault(str(table_name), set()).add(str(column_name))
            missing = []
            if "execution_profiles" not in present:
                missing.append("table execution_profiles")
            for table, columns in required_columns.items():
                for column in sorted(columns - present.get(table, set())):
                    missing.append(f"column {table}.{column}")
            if missing:
                raise RuntimeError(
                    "MySQL schema is not Falconest Compute Protocol 2.0; missing: "
                    + ", ".join(missing)
                )
            tls_cipher = str(
                ssl_status.get("Value") or ssl_status.get("VALUE") or ""
            )
            return {
                "database_version": str(server["version"]),
                "database_time": str(server["server_time"]),
                "protocol": "2.0",
                "configured_ssl_mode": str(self.config.mysql["ssl_mode"]),
                "tls_active": bool(tls_cipher),
                "tls_cipher": tls_cipher,
            }

    def enabled_profile_ids(self, local_profile_ids: tuple[str, ...]) -> tuple[str, ...]:
        if not local_profile_ids:
            return ()
        placeholders = ",".join(["%s"] * len(local_profile_ids))
        with self.connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT profile_id
                FROM execution_profiles
                WHERE profile_id IN ({placeholders})
                  AND enabled=1
                  AND status IN ('stable','candidate','retired')
                  AND output_protocol_version=%s
                """,
                (*local_profile_ids, OUTPUT_PROTOCOL_VERSION),
            )
            found = {str(row["profile_id"]) for row in cursor.fetchall()}
        return tuple(profile for profile in local_profile_ids if profile in found)

    def register_worker(self, capabilities: dict[str, Any]) -> None:
        now = utc8_now()
        with self.connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO workers
                  (worker_id, instance_id, hostname, worker_version, capabilities,
                   status, current_job_id, started_at, last_heartbeat_at)
                VALUES (%s,%s,%s,%s,%s,'ONLINE',NULL,%s,%s)
                ON DUPLICATE KEY UPDATE
                  instance_id=VALUES(instance_id), hostname=VALUES(hostname),
                  worker_version=VALUES(worker_version), capabilities=VALUES(capabilities),
                  status='ONLINE', current_job_id=NULL,
                  started_at=VALUES(started_at),
                  last_heartbeat_at=VALUES(last_heartbeat_at)
                """,
                (
                    self.config.worker_id,
                    self.config.instance_id,
                    self.config.hostname,
                    "0.4.0",
                    json.dumps(capabilities, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            conn.commit()

    def heartbeat_worker(self, current_job_id: str | None) -> bool:
        now = utc8_now()
        with self.connect() as conn, conn.cursor() as cursor:
            count = cursor.execute(
                """
                UPDATE workers
                SET last_heartbeat_at=%s, status='ONLINE', current_job_id=%s
                WHERE worker_id=%s AND instance_id=%s
                """,
                (now, current_job_id, self.config.worker_id, self.config.instance_id),
            )
            conn.commit()
            return count == 1

    def claim(self, supported_profile_ids: tuple[str, ...]) -> ClaimedJob | None:
        if not supported_profile_ids:
            return None
        lease_token = str(uuid.uuid4())
        now = utc8_now()
        lease_deadline = now + timedelta(seconds=self.config.lease_ttl_seconds)
        profile_placeholders = ",".join(["%s"] * len(supported_profile_ids))
        with self.connect() as conn, conn.cursor() as cursor:
            conn.begin()
            cursor.execute(
                f"""
                SELECT *
                FROM jobs
                WHERE profile_id IN ({profile_placeholders})
                  AND output_protocol_version=%s
                  AND attempt_count < max_attempts
                  AND (
                    (status IN ('QUEUED','RETRY_WAIT')
                     AND available_at <= %s)
                    OR
                    (status IN ({','.join(['%s'] * len(ACTIVE_STATUSES))})
                     AND lease_expires_at < %s)
                  )
                ORDER BY priority DESC, created_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (
                    *supported_profile_ids,
                    OUTPUT_PROTOCOL_VERSION,
                    now,
                    *ACTIVE_STATUSES,
                    now,
                ),
            )
            row = cursor.fetchone()
            if not row:
                conn.rollback()
                return None
            previous_status = row["status"]
            if previous_status in ACTIVE_STATUSES:
                cursor.execute(
                    """
                    UPDATE job_attempts
                    SET status='STALE', finished_at=%s,
                        error_code='LEASE_EXPIRED',
                        error_message='Lease expired and the job was reclaimed.'
                    WHERE job_id=%s AND attempt_no=%s AND status NOT IN ('SUCCEEDED','FAILED','STALE')
                    """,
                    (now, row["id"], row["attempt_count"]),
                )
            attempt_no = int(row["attempt_count"]) + 1
            cursor.execute(
                """
                UPDATE jobs
                SET status='CLAIMED', attempt_count=%s, lease_owner=%s, lease_token=%s,
                    lease_expires_at=%s,
                    progress_stage='CLAIMED', progress_percent=0,
                    error_code=NULL, error_message=NULL, updated_at=%s,
                    row_version=row_version+1
                WHERE id=%s
                """,
                (
                    attempt_no,
                    self.config.worker_id,
                    lease_token,
                    lease_deadline,
                    now,
                    row["id"],
                ),
            )
            cursor.execute(
                """
                INSERT INTO job_attempts
                  (job_id, attempt_no, worker_id, worker_instance_id, lease_token,
                   status, profile_id, framework, framework_version, mode,
                   output_protocol_version, started_at, last_heartbeat_at)
                VALUES (%s,%s,%s,%s,%s,'CLAIMED',%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    row["id"],
                    attempt_no,
                    self.config.worker_id,
                    self.config.instance_id,
                    lease_token,
                    row["profile_id"],
                    row["framework"],
                    row["framework_version"],
                    row["mode"],
                    row["output_protocol_version"],
                    now,
                    now,
                ),
            )
            self._event(
                cursor,
                row["id"],
                attempt_no,
                "CLAIMED",
                previous_status,
                "CLAIMED",
                {"lease_token": lease_token},
            )
            conn.commit()
            return ClaimedJob(
                id=row["id"],
                tenant_id=row["tenant_id"],
                input_bucket=row["input_bucket"],
                input_key=row["input_key"],
                input_etag=row.get("input_etag"),
                input_sha256=row.get("input_sha256"),
                input_size_bytes=(
                    int(row["input_size_bytes"])
                    if row.get("input_size_bytes") is not None
                    else None
                ),
                profile_id=row["profile_id"],
                profile_revision=int(row["profile_revision"]),
                profile_snapshot=self._json_value(row.get("profile_snapshot")),
                execution_options=self._json_value(row.get("execution_options")),
                framework=row["framework"],
                framework_version=row["framework_version"],
                mode=row["mode"],
                attempt_no=attempt_no,
                max_attempts=int(row["max_attempts"]),
                lease_token=lease_token,
                output_protocol_version=str(row["output_protocol_version"]),
            )

    def is_current_lease(self, job: ClaimedJob) -> bool:
        now = utc8_now()
        with self.connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT 1 FROM jobs
                WHERE id=%s AND lease_owner=%s AND lease_token=%s
                  AND lease_expires_at > %s
                  AND status IN (
                    'CLAIMED','DOWNLOADING','PREPARING',
                    'RUNNING','VALIDATING','UPLOADING'
                  )
                """,
                (job.id, self.config.worker_id, job.lease_token, now),
            )
            return cursor.fetchone() is not None

    def renew_lease(self, job: ClaimedJob) -> bool:
        now = utc8_now()
        lease_deadline = now + timedelta(seconds=self.config.lease_ttl_seconds)
        with self.connect() as conn, conn.cursor() as cursor:
            count = cursor.execute(
                """
                UPDATE jobs
                SET lease_expires_at=%s, updated_at=%s,
                    row_version=row_version+1
                WHERE id=%s AND lease_owner=%s AND lease_token=%s
                  AND status IN (
                    'CLAIMED','DOWNLOADING','PREPARING',
                    'RUNNING','VALIDATING','UPLOADING'
                  )
                """,
                (
                    lease_deadline,
                    now,
                    job.id,
                    self.config.worker_id,
                    job.lease_token,
                ),
            )
            if count == 1:
                cursor.execute(
                    """
                    UPDATE job_attempts SET last_heartbeat_at=%s
                    WHERE job_id=%s AND attempt_no=%s AND lease_token=%s
                    """,
                    (now, job.id, job.attempt_no, job.lease_token),
                )
            conn.commit()
            return count == 1

    def progress(
        self,
        job: ClaimedJob,
        status: str,
        percent: float,
        *,
        page_done: int | None = None,
        page_total: int | None = None,
        message: str | None = None,
    ) -> None:
        now = utc8_now()
        with self.connect() as conn, conn.cursor() as cursor:
            count = cursor.execute(
                """
                UPDATE jobs
                SET status=%s, progress_stage=%s, progress_percent=%s,
                    page_done=COALESCE(%s,page_done), page_total=COALESCE(%s,page_total),
                    progress_message=COALESCE(%s,progress_message),
                    updated_at=%s,
                    row_version=row_version+1
                WHERE id=%s AND lease_owner=%s AND lease_token=%s
                  AND lease_expires_at > %s
                """,
                (
                    status,
                    status,
                    max(0, min(percent, 99)),
                    page_done,
                    page_total,
                    message[:512] if message else None,
                    now,
                    job.id,
                    self.config.worker_id,
                    job.lease_token,
                    now,
                ),
            )
            if count != 1:
                conn.rollback()
                raise RuntimeError("Lease fencing rejected the progress update.")
            cursor.execute(
                """
                UPDATE job_attempts SET status=%s, last_heartbeat_at=%s
                WHERE job_id=%s AND attempt_no=%s AND lease_token=%s
                """,
                (status, now, job.id, job.attempt_no, job.lease_token),
            )
            conn.commit()

    def complete(
        self,
        job: ClaimedJob,
        bucket: str,
        manifest_key: str,
        metrics: dict[str, Any],
        *,
        needs_review: bool = False,
    ) -> None:
        now = utc8_now()
        terminal_status = "NEEDS_REVIEW" if needs_review else "SUCCEEDED"
        with self.connect() as conn, conn.cursor() as cursor:
            conn.begin()
            count = cursor.execute(
                """
                UPDATE jobs
                SET status=%s, progress_stage=%s, progress_percent=100,
                    progress_message=%s,
                    result_bucket=%s, result_manifest_key=%s, finished_at=%s,
                    lease_expires_at=NULL, updated_at=%s, row_version=row_version+1
                WHERE id=%s AND lease_owner=%s AND lease_token=%s
                  AND lease_expires_at > %s
                  AND status='UPLOADING'
                """,
                (
                    terminal_status,
                    terminal_status,
                    (
                        "转换完成，存在需要人工复核的质量问题"
                        if needs_review
                        else "转换完成"
                    ),
                    bucket,
                    manifest_key,
                    now,
                    now,
                    job.id,
                    self.config.worker_id,
                    job.lease_token,
                    now,
                ),
            )
            if count != 1:
                conn.rollback()
                raise RuntimeError("Lease fencing rejected the completion update.")
            cursor.execute(
                """
                UPDATE job_attempts
                SET status=%s, finished_at=%s,
                    result_manifest_key=%s, metrics=%s
                WHERE job_id=%s AND attempt_no=%s AND lease_token=%s
                """,
                (
                    terminal_status,
                    now,
                    manifest_key,
                    json.dumps(metrics, ensure_ascii=False),
                    job.id,
                    job.attempt_no,
                    job.lease_token,
                ),
            )
            self._event(
                cursor,
                job.id,
                job.attempt_no,
                terminal_status,
                "UPLOADING",
                terminal_status,
                {},
            )
            conn.commit()

    def fail(self, job: ClaimedJob, code: str, message: str, retryable: bool) -> None:
        delays = self.config.retry_delays_seconds
        terminal = not retryable or job.attempt_no >= job.max_attempts
        status = "FAILED_FINAL" if terminal else "RETRY_WAIT"
        delay = delays[min(job.attempt_no - 1, len(delays) - 1)]
        now = utc8_now()
        retry_at = now + timedelta(seconds=delay)
        with self.connect() as conn, conn.cursor() as cursor:
            conn.begin()
            count = cursor.execute(
                """
                UPDATE jobs
                SET status=%s, available_at=IF(%s,available_at,%s),
                    error_code=%s, error_message=%s, lease_expires_at=NULL,
                    finished_at=IF(%s,%s,NULL), updated_at=%s,
                    row_version=row_version+1
                WHERE id=%s AND lease_owner=%s AND lease_token=%s
                """,
                (
                    status,
                    terminal,
                    retry_at,
                    code,
                    message[:65535],
                    terminal,
                    now,
                    now,
                    job.id,
                    self.config.worker_id,
                    job.lease_token,
                ),
            )
            if count == 1:
                cursor.execute(
                    """
                    UPDATE job_attempts
                    SET status='FAILED', finished_at=%s,
                        error_code=%s, error_message=%s
                    WHERE job_id=%s AND attempt_no=%s AND lease_token=%s
                    """,
                    (
                        now,
                        code,
                        message[:65535],
                        job.id,
                        job.attempt_no,
                        job.lease_token,
                    ),
                )
                self._event(cursor, job.id, job.attempt_no, "FAILED", None, status, {"code": code})
                conn.commit()
            else:
                conn.rollback()

    @staticmethod
    def _json_value(value: object) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        if isinstance(value, str) and value:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        return {}

    def _event(
        self,
        cursor,
        job_id: str,
        attempt_no: int,
        event_type: str,
        from_status: str | None,
        to_status: str | None,
        detail: dict[str, Any],
    ) -> None:
        cursor.execute(
            """
            INSERT INTO job_events
              (job_id, attempt_no, event_type, from_status, to_status, actor, detail,
               created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                job_id,
                attempt_no,
                event_type,
                from_status,
                to_status,
                self.config.worker_id,
                json.dumps(detail, ensure_ascii=False),
                utc8_now(),
            ),
        )
