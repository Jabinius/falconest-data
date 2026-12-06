from __future__ import annotations

import argparse
import json
from pathlib import Path

import pymysql

from pipeline.util import PROJECT_ROOT
from worker.config import load_config
from worker.db import QueueDatabase


def _statements(path: Path) -> list[str]:
    lines = [
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    return [statement.strip() for statement in "\n".join(lines).split(";")
            if statement.strip()]


def apply_migration(config_path: Path, migration_path: Path) -> dict[str, object]:
    config = load_config(config_path)
    database = QueueDatabase(config)
    statements = _statements(migration_path)
    with database.connect() as connection, connection.cursor() as cursor:
        for statement in statements:
            try:
                cursor.execute(statement)
            except pymysql.err.OperationalError as exc:
                if exc.args and int(exc.args[0]) == 1060:
                    continue
                raise
        connection.commit()
    return {
        "migration": migration_path.name,
        "statement_count": len(statements),
        "database": str(config.mysql["database"]),
        "protocol_check": database.check_protocol_v2(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-worker-migrate")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.local.yaml",
    )
    parser.add_argument(
        "--migration",
        type=Path,
        default=(
            PROJECT_ROOT
            / "worker"
            / "migrations"
            / "004_output_protocol_3_0_1.sql"
        ),
    )
    arguments = parser.parse_args()
    result = apply_migration(
        arguments.config.resolve(),
        arguments.migration.resolve(),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
