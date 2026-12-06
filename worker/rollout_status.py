from __future__ import annotations

import argparse
import json
from pathlib import Path

from pipeline.util import PROJECT_ROOT
from worker.config import load_config
from worker.db import ACTIVE_STATUSES, QueueDatabase


def inspect(config_path: Path) -> dict[str, object]:
    config = load_config(config_path)
    database = QueueDatabase(config)
    status_placeholders = ",".join(["%s"] * len(ACTIVE_STATUSES))
    with database.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name,column_name,column_type
            FROM information_schema.columns
            WHERE table_schema=%s
              AND table_name IN ('jobs','job_attempts')
              AND column_name='status'
            ORDER BY table_name
            """,
            (config.mysql["database"],),
        )
        status_columns = cursor.fetchall()
        cursor.execute(
            f"""
            SELECT id,status,attempt_count,lease_owner,progress_stage,
                   progress_percent,updated_at
            FROM jobs
            WHERE status IN ({status_placeholders})
            ORDER BY updated_at DESC
            LIMIT 20
            """,
            ACTIVE_STATUSES,
        )
        active_jobs = cursor.fetchall()
        cursor.execute(
            """
            SELECT status,COUNT(*) AS count
            FROM jobs
            GROUP BY status
            ORDER BY status
            """
        )
        job_counts = cursor.fetchall()
        cursor.execute(
            """
            SELECT id,status,attempt_count,output_protocol_version,
                   result_manifest_key,updated_at
            FROM jobs
            ORDER BY updated_at DESC
            LIMIT 10
            """
        )
        recent_jobs = cursor.fetchall()
        cursor.execute(
            """
            SELECT table_name,column_name,column_type,is_nullable,column_default,extra
            FROM information_schema.columns
            WHERE table_schema=%s AND table_name IN ('jobs','job_events')
            ORDER BY table_name,ordinal_position
            """,
            (config.mysql["database"],),
        )
        queue_columns = cursor.fetchall()
        cursor.execute(
            """
            SELECT profile_id,revision,framework,framework_version,mode,
                   enabled,status,output_protocol_version
            FROM execution_profiles
            ORDER BY profile_id
            """
        )
        profiles = cursor.fetchall()
    return {
        "database": str(config.mysql["database"]),
        "status_columns": status_columns,
        "active_jobs": active_jobs,
        "job_counts": job_counts,
        "recent_jobs": recent_jobs,
        "queue_columns": queue_columns,
        "profiles": profiles,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-rollout-status")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    arguments = parser.parse_args()
    print(
        json.dumps(
            inspect(arguments.config.resolve()),
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
