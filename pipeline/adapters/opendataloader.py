from __future__ import annotations

import os
import platform
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


# ASCII SUB is a single, unambiguous raw-evidence sentinel. It survives both
# Windows and Linux Java launchers, unlike non-ASCII replacement arguments, and
# does not perturb heading heuristics like a multi-character marker does.
INVALID_GLYPH_MARKER = "\x1a"


class OpenDataLoaderAdapter(FrameworkAdapter):
    @staticmethod
    def _platform_name() -> str:
        return os.name

    def _root(self) -> Path:
        return self.frameworks_root() / "opendataloader-pdf"

    def _cli(self) -> Path:
        return self._root() / ".venv" / "Scripts" / "opendataloader-pdf.exe"

    def _java_home(self) -> Path:
        configured = os.environ.get("FALCONEST_JAVA_HOME") or os.environ.get(
            "JAVA_HOME"
        )
        if configured:
            return Path(configured).expanduser().resolve()
        return (
            self._root()
            / "runtime"
            / "temurin-jre-21.0.11+10"
            / "jdk-21.0.11+10-jre"
        )

    def _java(self) -> Path:
        name = "java.exe" if self._platform_name() == "nt" else "java"
        return self._java_home() / "bin" / name

    def _jar(self) -> Path:
        return (
            self._root()
            / ".venv"
            / "Lib"
            / "site-packages"
            / "opendataloader_pdf"
            / "jar"
            / "opendataloader-pdf-cli.jar"
        )

    def doctor(self) -> dict[str, Any]:
        direct_java = self._platform_name() != "nt" or not self._cli().is_file()
        required = [self._java(), self._jar()]
        if not direct_java:
            required.append(self._cli())
        missing = [str(path) for path in required if not path.is_file()]
        return {
            "framework": "opendataloader-pdf",
            "version": self.version,
            "ok": not missing,
            "offline": True,
            "missing": missing,
            "runtime_kind": "java-jar" if direct_java else "windows-wrapper",
            "platform": {
                "system": platform.system().lower(),
                "machine": platform.machine().lower(),
            },
            "executable": str(self._java() if direct_java else self._cli()),
            "java_home": str(self._java_home()),
            "java": str(self._java()),
            "jar": str(self._jar()),
        }

    def _launcher(self) -> list[str]:
        if self._platform_name() == "nt" and self._cli().is_file():
            return [str(self._cli())]
        return [
            str(self._java()),
            "-Djava.awt.headless=true",
            "-Dapple.awt.UIElement=true",
            "-jar",
            str(self._jar()),
        ]

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest["modes"]:
            raise ValueError(f"Unsupported OpenDataLoader mode: {mode}")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(
                f"OpenDataLoader doctor failed: {health['missing']}"
            )
        raw_dir.mkdir(parents=True, exist_ok=True)
        table_method = "cluster" if mode == "local-cluster" else "default"
        env = self.runtime_environment({"JAVA_HOME": str(self._java_home())})
        path_key = next(
            (key for key in env if key.lower() == "path"),
            "PATH",
        )
        env[path_key] = (
            str(self._java_home() / "bin")
            + os.pathsep
            + env.get(path_key, "")
        )
        command = [
            *self._launcher(),
            str(source),
            "--output-dir",
            str(raw_dir),
            "--format",
            "json,html,markdown,text",
            "--table-method",
            table_method,
            "--reading-order",
            "xycut",
            "--markdown-with-html",
            "--image-output",
            "external",
            "--image-format",
            "png",
            "--replace-invalid-chars",
            INVALID_GLYPH_MARKER,
            "--threads",
            "4",
            "--quiet",
        ]
        elapsed, _ = self._run(
            command,
            env=env,
            cwd=self._root(),
            log_dir=raw_dir.parent / "logs",
            timeout=900,
        )
        markdown = max(
            raw_dir.glob("*.md"),
            key=lambda item: item.stat().st_mtime,
            default=None,
        )
        structured = max(
            raw_dir.glob("*.json"),
            key=lambda item: item.stat().st_mtime,
            default=None,
        )
        if not markdown or not structured:
            raise RuntimeError(
                "OpenDataLoader exited without the required Markdown and JSON "
                "outputs."
            )
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=markdown,
            structured_path=structured,
            elapsed_seconds=elapsed,
            command=command,
        )
