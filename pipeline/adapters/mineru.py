from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


class MinerUAdapter(FrameworkAdapter):
    def _runtime(self) -> Path:
        return self.frameworks_root() / "mineru" / "versions" / self.version / "runtime"

    def _exe(self) -> Path:
        return self._runtime() / ".venv" / "Scripts" / "mineru.exe"

    def _runtime_python(self) -> Path | None:
        """Return the relocatable bundled interpreter when the uv shim is stale.

        The repository was physically moved under ``pipeline/``.  Older uv
        console shims still embed the pre-migration ``MinerU/.venv`` path and
        fail before Python starts.  The runtime contains its own interpreter;
        invoking the module directly keeps execution local and avoids
        rewriting a binary launcher in place.
        """
        root = self._runtime() / "runtime" / "python"
        candidates = sorted(root.glob("*/python.exe"))
        return candidates[-1] if candidates else None

    def _config(self) -> Path:
        return self.frameworks_root() / "mineru" / "versions" / self.version / "config" / "mineru.json"

    def doctor(self) -> dict[str, Any]:
        missing = []
        for path in (self._exe(), self._config()):
            if not path.is_file():
                missing.append(str(path))
        runtime_python = self._runtime_python()
        if runtime_python is None:
            missing.append(str(self._runtime() / "runtime" / "python" / "*/python.exe"))
        for model in self.manifest.get("models", []):
            model_path = self.project_root / model["path"]
            if not model_path.exists():
                missing.append(str(model_path))
        return {
            "framework": "mineru",
            "version": self.version,
            "ok": not missing,
            "offline": True,
            "missing": missing,
            "executable": str(self._exe()),
            "runtime_python": str(runtime_python) if runtime_python else None,
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest["modes"]:
            raise ValueError(f"Unsupported MinerU mode: {mode}")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(f"MinerU doctor failed: {health['missing']}")
        raw_dir.mkdir(parents=True, exist_ok=True)
        runtime = self._runtime()
        env = self.runtime_environment(
            {
                "CUDA_VISIBLE_DEVICES": "0",
                "MINERU_TOOLS_CONFIG_JSON": str(self._config()),
                "MINERU_MODEL_SOURCE": "local",
                "MINERU_FORMULA_ENABLE": "true",
                "MINERU_TABLE_ENABLE": "true",
                "MINERU_TABLE_MERGE_ENABLE": "true",
                "MINERU_API_MAX_CONCURRENT_REQUESTS": "1",
                "MINERU_PROCESSING_WINDOW_SIZE": "4",
                "MINERU_PDF_RENDER_THREADS": "4",
                "MINERU_TASK_RESULT_TIMEOUT_SECONDS": "21600",
                "HF_HOME": str(runtime / "models" / "huggingface"),
                "MODELSCOPE_CACHE": str(runtime / "models" / "modelscope"),
                "UV_CACHE_DIR": str(runtime / ".cache" / "uv"),
            }
        )
        runtime_python = self._runtime_python()
        if runtime_python:
            site_packages = self._runtime() / ".venv" / "Lib" / "site-packages"
            existing_pythonpath = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(
                value for value in (str(site_packages), existing_pythonpath) if value
            )
        # Prefer the relocatable interpreter.  The generated mineru.exe is a
        # uv trampoline with an obsolete absolute path after the four-directory
        # migration; the direct module invocation is equivalent and auditable.
        command = [
            str(runtime_python) if runtime_python else str(self._exe()),
        ]
        if runtime_python:
            command += ["-m", "mineru.cli.client"]
        command += [
            "-p",
            str(source),
            "-o",
            str(raw_dir),
            "--formula",
            "true",
            "--table",
            "true",
            "--image-analysis",
            "true",
        ]
        if mode == "pipeline-ocr":
            command += ["-m", "ocr", "-b", "pipeline"]
        elif mode == "vlm-engine":
            command += ["-b", "vlm-engine"]
        else:
            command += ["-m", "auto", "-b", "hybrid-engine", "--effort", "high"]
        elapsed, _ = self._run(
            command,
            env=env,
            cwd=runtime,
            log_dir=raw_dir.parent / "logs",
            timeout=21600,
        )
        markdown = max(raw_dir.rglob("*.md"), key=lambda item: item.stat().st_mtime, default=None)
        v2_candidates = list(raw_dir.rglob("*_content_list_v2.json"))
        structured = (
            max(v2_candidates, key=lambda item: item.stat().st_mtime)
            if v2_candidates
            else max(
                raw_dir.rglob("*_content_list.json"),
                key=lambda item: item.stat().st_mtime,
                default=None,
            )
        )
        return ConversionResult(raw_dir, markdown, structured, elapsed, command)
