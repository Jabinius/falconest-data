"""Manifest-only adapters for discovered candidates that are not runnable.

Keeping these entries in the registry makes capability gaps visible without
allowing an incomplete upstream checkout to masquerade as a successful
converter.  The adapter is intentionally fail-closed in both profiles.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


class UnavailableAdapter(FrameworkAdapter):
    def doctor(self) -> dict[str, Any]:
        reason = self.manifest.get("not_runnable_reason") or self.manifest.get(
            "promotion_gate", "candidate is manifest-only"
        )
        return {
            "framework": self.manifest.get("framework", "unknown"),
            "version": self.version,
            "status": self.manifest.get("status", "discovered/not-runnable"),
            "ok": False,
            "offline": self.execution_profile == "local",
            "execution_profile": self.execution_profile,
            "network_policy": self.network_policy,
            "missing": list(self.manifest.get("missing_resources", [])),
            "reason": reason,
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        health = self.doctor()
        raise RuntimeError(
            f"{self.manifest.get('framework', 'candidate')} is not runnable locally: "
            f"{health['reason']}"
        )
