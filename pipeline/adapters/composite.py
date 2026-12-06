"""Deterministic composition adapter.

The first implementation intentionally delegates to one configured primary
stage and records the complete stage plan.  It is a safe foundation for
multi-stage residual repair: no missing child or unscored arbitration is
silently treated as a successful conversion.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.registry import load_adapter


class CompositeAdapter(FrameworkAdapter):
    def _stage_names(self) -> list[str]:
        stages = self.manifest.get("stages", [])
        return [str(item) for item in stages]

    def doctor(self) -> dict[str, Any]:
        children: list[dict[str, Any]] = []
        for name in self._stage_names():
            try:
                child = load_adapter(name, execution_profile=self.execution_profile)
                children.append(child.ensure_local())
            except Exception as exc:
                children.append({"framework": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return {
            "framework": self.manifest.get("framework", "composite-agent"),
            "version": self.version,
            "ok": bool(children) and all(item.get("ok", False) for item in children),
            "offline": self.execution_profile == "local",
            "execution_profile": self.execution_profile,
            "network_policy": self.network_policy,
            "stages": children,
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest.get("modes", []):
            raise ValueError(f"Unsupported composite mode: {mode}")
        if not self._stage_names():
            raise RuntimeError("Composite manifest has no stages")
        primary_name = self.manifest.get("primary_stage", self._stage_names()[-1])
        started = time.monotonic()
        child = load_adapter(primary_name, execution_profile=self.execution_profile)
        raw_dir.mkdir(parents=True, exist_ok=True)
        plan = {
            "framework": self.manifest.get("framework"),
            "version": self.version,
            "execution_profile": self.execution_profile,
            "stages": self._stage_names(),
            "primary_stage": primary_name,
            "note": "Only the primary stage is executed until each residual stage has a scored fusion contract.",
        }
        (raw_dir / "composition-plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result = child.convert(source, raw_dir / "primary", child.manifest.get("default_mode", mode))
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=result.markdown_path,
            structured_path=result.structured_path,
            elapsed_seconds=time.monotonic() - started,
            command=result.command,
        )
