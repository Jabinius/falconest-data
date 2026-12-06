from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Four business roots.  Code should use these constants instead of rebuilding
# paths that used to point at root-level frameworks/models/data directories.
RUNTIME_ROOT = PROJECT_ROOT / "pipeline"
FRAMEWORKS_ROOT = RUNTIME_ROOT / "frameworks"
MODELS_ROOT = RUNTIME_ROOT / "models"
RUNTIME_DATA_ROOT = RUNTIME_ROOT / "data"
EVALUATION_ROOT = PROJECT_ROOT / "benchmarks"
WORKER_ROOT = PROJECT_ROOT / "worker"
OPERATIONS_ROOT = PROJECT_ROOT / "operations"


def resolve_project_path(value: str | Path) -> Path:
    path = Path(value)
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return slug or "document"


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def copy_tree_contents(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        destination = target / child.name
        if child.is_dir():
            shutil.copytree(child, destination, dirs_exist_ok=True)
        else:
            shutil.copy2(child, destination)


def offline_environment(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for secret_name in (
        "OPENAI_API_KEY",
        "MISTRAL_API_KEY",
        "ZHIPUAI_API_KEY",
        "MINERU_API_TOKEN",
        "PADDLEOCR_API_KEY",
    ):
        env.pop(secret_name, None)
    env.update(
        {
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "DOCLING_ENABLE_REMOTE_SERVICES": "0",
            "MODELSCOPE_DISABLE_UPDATE_CHECK": "1",
            "NO_PROXY": "*",
            "FALCONEST_NETWORK_POLICY": "none",
        }
    )
    if extra:
        env.update(extra)
    return env
