from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


TERMINAL_STATES = {"SUCCEEDED", "NEEDS_REVIEW", "FAILED", "CANCELLED"}


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class LocalJobStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_jobs (
                    id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    source_path TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    framework TEXT NOT NULL,
                    framework_version TEXT,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_stage TEXT NOT NULL,
                    progress_percent REAL NOT NULL DEFAULT 0,
                    run_dir TEXT,
                    process_id INTEGER,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    retry_of TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_local_jobs_status_created
                    ON local_jobs(status, created_at);
                CREATE TABLE IF NOT EXISTS local_job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES local_jobs(id)
                );
                """
            )
            stale = connection.execute(
                "SELECT id FROM local_jobs WHERE status='RUNNING'"
            ).fetchall()
            for row in stale:
                connection.execute(
                    """
                    UPDATE local_jobs
                    SET status='FAILED', progress_stage='INTERRUPTED',
                        error_message='管理服务重启，旧进程状态未知；请人工确认后重试。',
                        finished_at=?, updated_at=?
                    WHERE id=?
                    """,
                    (utc_now(), utc_now(), row["id"]),
                )
                self._event(
                    connection,
                    row["id"],
                    "RECOVERED_AS_FAILED",
                    {"reason": "admin_restart"},
                )

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        job_id: str,
        event_type: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO local_job_events(job_id,event_type,detail,created_at)
            VALUES (?,?,?,?)
            """,
            (
                job_id,
                event_type,
                json.dumps(detail or {}, ensure_ascii=False),
                utc_now(),
            ),
        )

    def create(
        self,
        *,
        source_path: Path,
        file_name: str,
        framework: str,
        framework_version: str | None,
        mode: str,
        idempotency_key: str,
        retry_of: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        job_id = str(uuid.uuid4())
        now = utc_now()
        with self.connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO local_jobs(
                        id,idempotency_key,source_path,file_name,framework,
                        framework_version,mode,status,progress_stage,
                        progress_percent,retry_of,created_at,updated_at
                    ) VALUES (?,?,?,?,?,?,?,'QUEUED','QUEUED',0,?,?,?)
                    """,
                    (
                        job_id,
                        idempotency_key,
                        str(source_path),
                        file_name,
                        framework,
                        framework_version,
                        mode,
                        retry_of,
                        now,
                        now,
                    ),
                )
                self._event(connection, job_id, "CREATED", {"retry_of": retry_of})
                created = True
            except sqlite3.IntegrityError:
                created = False
                row = connection.execute(
                    "SELECT * FROM local_jobs WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise
                return dict(row), created
            row = connection.execute(
                "SELECT * FROM local_jobs WHERE id=?", (job_id,)
            ).fetchone()
            return dict(row), created

    def list(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM local_jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM local_jobs WHERE id=?", (job_id,)
            ).fetchone()
            return self._row(row)

    def events(self, job_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT event_type,detail,created_at
                FROM local_job_events WHERE job_id=? ORDER BY id
                """,
                (job_id,),
            ).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["detail"] = json.loads(item["detail"] or "{}")
                result.append(item)
            return result

    def claim_next(self) -> dict[str, Any] | None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM local_jobs
                WHERE status='QUEUED' AND cancel_requested=0
                ORDER BY created_at LIMIT 1
                """
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            connection.execute(
                """
                UPDATE local_jobs
                SET status='RUNNING',progress_stage='PREPARING',
                    progress_percent=5,updated_at=?
                WHERE id=? AND status='QUEUED'
                """,
                (utc_now(), row["id"]),
            )
            self._event(connection, row["id"], "CLAIMED")
            claimed = connection.execute(
                "SELECT * FROM local_jobs WHERE id=?", (row["id"],)
            ).fetchone()
            connection.commit()
            return self._row(claimed)

    def update(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        percent: float | None = None,
        process_id: int | None = None,
        run_dir: Path | None = None,
        error: str | None = None,
        finished: bool = False,
        event: str | None = None,
    ) -> bool:
        fields = ["updated_at=?"]
        values: list[Any] = [utc_now()]
        for column, value in (
            ("status", status),
            ("progress_stage", stage),
            ("progress_percent", percent),
            ("process_id", process_id),
            ("run_dir", str(run_dir) if run_dir else None),
            ("error_message", error),
        ):
            if value is not None:
                fields.append(f"{column}=?")
                values.append(value)
        if finished:
            fields.append("finished_at=?")
            values.append(utc_now())
        values.append(job_id)
        with self.connect() as connection:
            cursor = connection.execute(
                f"UPDATE local_jobs SET {','.join(fields)} WHERE id=?",
                values,
            )
            if cursor.rowcount == 1 and event:
                self._event(connection, job_id, event)
            return cursor.rowcount == 1

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM local_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            if row["status"] in TERMINAL_STATES:
                return dict(row)
            connection.execute(
                """
                UPDATE local_jobs
                SET cancel_requested=1,status='CANCELLED',
                    progress_stage='CANCELLED',finished_at=?,updated_at=?
                WHERE id=?
                """,
                (utc_now(), utc_now(), job_id),
            )
            self._event(connection, job_id, "CANCELLED")
            return dict(
                connection.execute(
                    "SELECT * FROM local_jobs WHERE id=?", (job_id,)
                ).fetchone()
            )

    def cancellation_requested(self, job_id: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM local_jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            return bool(row and row["cancel_requested"])

