from __future__ import annotations

import shutil
import os
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pipeline.util import PROJECT_ROOT, read_json
from pipeline.util import offline_environment


@dataclass
class ConversionResult:
    raw_result_dir: Path
    markdown_path: Path | None = None
    structured_path: Path | None = None
    elapsed_seconds: float = 0.0
    command: list[str] | None = None


class FrameworkAdapter(ABC):
    def __init__(
        self,
        version: str,
        manifest_path: Path,
        *,
        execution_profile: str = "local",
    ):
        self.version = version
        self.manifest_path = manifest_path
        self.manifest = read_json(manifest_path)
        self.project_root = PROJECT_ROOT
        if execution_profile not in {"local", "online"}:
            raise ValueError(
                "execution_profile must be 'local' or 'online', "
                f"got {execution_profile!r}"
            )
        self.execution_profile = execution_profile

    @property
    def network_policy(self) -> str:
        """Effective network policy recorded in run provenance."""

        return "none" if self.execution_profile == "local" else "allowed"

    def frameworks_root(self) -> Path:
        """Resolve the refactored root while retaining fixture compatibility."""

        candidate = self.project_root / "pipeline" / "frameworks"
        return candidate if candidate.exists() else self.project_root / "frameworks"

    def models_root(self) -> Path:
        candidate = self.project_root / "pipeline" / "models"
        return candidate if candidate.exists() else self.project_root / "models"

    def ensure_local(self) -> dict[str, Any]:
        """Describe local readiness without downloading implicitly."""

        result = self.doctor()
        result.setdefault("execution_profile", self.execution_profile)
        result.setdefault("network_policy", self.network_policy)
        result.setdefault("install_required", not bool(result.get("ok")))
        return result

    def runtime_environment(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Build an environment consistent with the explicit execution profile."""

        if self.execution_profile == "local":
            return offline_environment(extra)
        environment = os.environ.copy()
        if extra:
            environment.update(extra)
        environment.setdefault("FALCONEST_NETWORK_POLICY", "allowed")
        return environment

    def capabilities(self) -> dict[str, Any]:
        return {
            key: self.manifest.get(key)
            for key in ("framework", "version", "status", "modes", "default_mode", "inputs", "outputs", "offline")
        }

    def version_info(self) -> dict[str, Any]:
        return self.manifest

    @abstractmethod
    def doctor(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        raise NotImplementedError

    def _run(
        self,
        command: list[str],
        *,
        env: dict[str, str],
        cwd: Path | None,
        log_dir: Path,
        timeout: int | None = None,
    ) -> tuple[float, subprocess.CompletedProcess[str]]:
        log_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        try:
            result = subprocess.run(
                command,
                cwd=cwd,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            (log_dir / "stdout.log").write_text(stdout, encoding="utf-8")
            (log_dir / "stderr.log").write_text(stderr, encoding="utf-8")
            raise
        elapsed = time.monotonic() - started
        (log_dir / "stdout.log").write_text(result.stdout or "", encoding="utf-8")
        (log_dir / "stderr.log").write_text(result.stderr or "", encoding="utf-8")
        if result.returncode:
            tail = (result.stderr or result.stdout or "")[-4000:]
            raise RuntimeError(
                f"{self.manifest['framework']} exited with {result.returncode}: {tail}"
            )
        return elapsed, result

    @staticmethod
    def command_exists(command: str) -> bool:
        return shutil.which(command) is not None
