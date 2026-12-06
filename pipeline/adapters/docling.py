from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


class DoclingAdapter(FrameworkAdapter):
    def _root(self) -> Path:
        return self.frameworks_root() / "docling" / "versions" / self.version

    def _exe(self) -> Path:
        return self._root() / ".venv" / "Scripts" / "docling.exe"

    def _artifacts(self) -> Path:
        return self.models_root() / "docling" / self.version

    def _available_enrichments(self) -> dict[str, bool]:
        names = {
            item.name.lower()
            for item in self._artifacts().iterdir()
            if item.is_dir()
        } if self._artifacts().is_dir() else set()
        return {
            "formula": any("codeformula" in name for name in names),
            "code": any("codeformula" in name for name in names),
            "picture_description": any(
                token in name
                for name in names
                for token in ("picture", "smolvlm", "granite-vision")
            ),
            "chart_extraction": any("chart" in name for name in names),
        }

    @staticmethod
    def _mode_parts(mode: str) -> tuple[str, str]:
        """Split the semantic mode from its explicit execution device."""
        if mode.endswith("-cpu"):
            return mode[:-4], "cpu"
        if mode.endswith("-cuda"):
            return mode[:-5], "cuda"
        requested = os.environ.get("FALCONEST_DOCLING_DEVICE", "cuda").strip().lower()
        if requested not in {"cpu", "cuda"}:
            requested = "cuda"
        return mode, requested

    def doctor(self) -> dict[str, Any]:
        missing = []
        if not self._exe().is_file():
            missing.append(str(self._exe()))
        if not self._artifacts().is_dir() or not any(self._artifacts().iterdir()):
            missing.append(str(self._artifacts()))
        return {
            "framework": "docling",
            "version": self.version,
            "ok": not missing,
            "offline": True,
            "missing": missing,
            "executable": str(self._exe()),
            "artifacts_path": str(self._artifacts()),
            "supported_devices": ["cpu", "cuda"],
            "available_enrichments": self._available_enrichments(),
        }

    @staticmethod
    def _needs_ocr(source: Path) -> bool:
        if source.suffix.lower() != ".pdf":
            return True
        try:
            document = pdfium.PdfDocument(str(source))
            characters = 0
            sampled = min(len(document), 8)
            for index in range(sampled):
                page = document[index]
                text_page = page.get_textpage()
                characters += len(text_page.get_text_range().strip())
                text_page.close()
                page.close()
            document.close()
            return characters < max(80, sampled * 40)
        except Exception:
            return True

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest["modes"]:
            raise ValueError(f"Unsupported Docling mode: {mode}")
        semantic_mode, device = self._mode_parts(mode)
        if semantic_mode not in {"standard-accurate", "standard-fast"}:
            raise ValueError(f"Unsupported Docling semantic mode: {mode}")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError(f"Docling doctor failed: {health['missing']}")
        raw_dir.mkdir(parents=True, exist_ok=True)
        table_mode = "accurate" if semantic_mode == "standard-accurate" else "fast"
        env = self.runtime_environment({"DOCLING_ARTIFACTS_PATH": str(self._artifacts())})
        command = [
            str(self._exe()),
            "convert",
            str(source),
            "--pipeline",
            "standard",
            "--to",
            "json",
            "--to",
            "md",
            "--to",
            "html",
            "--image-export-mode",
            "referenced",
            "--artifacts-path",
            str(self._artifacts()),
            "--table-mode",
            table_mode,
            "--enrich-formula",
            "--page-batch-size",
            "1",
            "--num-threads",
            "4",
            "--abort-on-error",
            "--device",
            device,
            "--output",
            str(raw_dir),
            "--no-enable-remote-services",
        ]
        enrichments = self._available_enrichments()
        if enrichments["code"]:
            command.append("--enrich-code")
        if enrichments["picture_description"]:
            command.append("--enrich-picture-description")
        if enrichments["chart_extraction"]:
            command.append("--enrich-chart-extraction")
        command.append("--ocr" if self._needs_ocr(source) else "--no-ocr")
        elapsed, _ = self._run(
            command,
            env=env,
            cwd=self._root(),
            log_dir=raw_dir.parent / "logs",
            timeout=21600,
        )
        markdown = max(raw_dir.rglob("*.md"), key=lambda item: item.stat().st_mtime, default=None)
        structured_candidates = [
            item for item in raw_dir.rglob("*.json") if not item.name.endswith(".meta.json")
        ]
        structured = max(
            structured_candidates, key=lambda item: item.stat().st_mtime, default=None
        )
        if not markdown or not structured:
            stderr_path = raw_dir.parent / "logs" / "stderr.log"
            detail = (
                stderr_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                if stderr_path.is_file()
                else ""
            )
            raise RuntimeError(
                "Docling exited without the required Markdown and JSON outputs. "
                + detail
            )
        return ConversionResult(raw_dir, markdown, structured, elapsed, command)
