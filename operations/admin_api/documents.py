"""Allowlisted console documentation access."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.util import PROJECT_ROOT


DOC_ROOT = PROJECT_ROOT / "operations" / "docs" / "console"
DOCS: dict[str, tuple[str, str]] = {
    "run": ("运行说明", "run.md"),
    "tools": ("工具说明", "tools.md"),
    "evaluation": ("评测说明", "evaluation.md"),
    "system": ("系统说明", "system.md"),
    "api-migration": ("管理 API 迁移", "API_MIGRATION.md"),
}


def _path(document_id: str) -> Path:
    item = DOCS.get(document_id)
    if item is None:
        raise KeyError(document_id)
    path = (DOC_ROOT / item[1]).resolve()
    if DOC_ROOT.resolve() not in path.parents:
        raise KeyError(document_id)
    return path


def document_catalog() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for document_id, (title, filename) in DOCS.items():
        path = _path(document_id)
        updated_at = None
        if path.is_file():
            updated_at = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
        rows.append(
            {
                "id": document_id,
                "title": title,
                "format": "markdown",
                "available": path.is_file(),
                "updated_at": updated_at,
                "url": f"/api/v1/docs/{document_id}",
            }
        )
    return rows


def read_document(document_id: str) -> dict[str, Any]:
    path = _path(document_id)
    if not path.is_file():
        raise KeyError(document_id)
    return {
        "id": document_id,
        "title": DOCS[document_id][0],
        "format": "markdown",
        "path": str(path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "content": path.read_text(encoding="utf-8"),
    }

