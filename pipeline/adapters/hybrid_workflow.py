"""Region-aware local document parsing workflow.

This adapter is the executable assembly point for the document parsing design:
an offline, source-PDF-only router runs a semantic primary, records the layout
and residual specialist work, and renders the selected crops as auditable
evidence.  Recognition candidates are never silently promoted over the
primary result; promotion still requires an OmniDocBench-scored fusion rule.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.registry import load_adapter
from pipeline.routing.pdf_region_risk import analyze_pdf
from pipeline.routing.region_execution import (
    build_region_execution_plan,
    render_region_crops,
)


class HybridWorkflowAdapter(FrameworkAdapter):
    """Run the local routed parser and materialize specialist evidence."""

    def _primary(self) -> FrameworkAdapter:
        name = str(self.manifest.get("primary_framework", "resilient-local-pdf"))
        version = str(self.manifest.get("primary_version", "1.8.0"))
        return load_adapter(name, version, execution_profile=self.execution_profile)

    def doctor(self) -> dict[str, Any]:
        primary = self._primary().ensure_local()
        return {
            "framework": self.manifest.get("framework", "hybrid-workflow"),
            "version": self.version,
            "ok": bool(primary.get("ok")),
            "offline": self.execution_profile == "local",
            "execution_profile": self.execution_profile,
            "network_policy": self.network_policy,
            "primary": primary,
            "workflow_stages": self.manifest.get("stages", []),
            "claim_boundary": (
                "The primary conversion is executable locally. Region specialist crops are "
                "materialized as evidence; no unscored crop result is automatically fused."
            ),
        }

    @staticmethod
    def _write_json(path: Path, value: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest.get("modes", []):
            raise ValueError(f"Unsupported hybrid workflow mode: {mode}")
        if source.suffix.casefold() != ".pdf":
            raise ValueError("hybrid workflow only accepts PDF input")

        raw_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        stages: list[dict[str, Any]] = []

        primary = self._primary()
        primary_dir = raw_dir / "primary"
        stage_started = time.monotonic()
        result = primary.convert(
            source,
            primary_dir,
            str(self.manifest.get("primary_mode", "adaptive-document-type-route")),
        )
        stages.append(
            {
                "name": "semantic-primary",
                "framework": primary.manifest.get("framework"),
                "version": primary.version,
                "status": "COMPLETED",
                "elapsed_seconds": time.monotonic() - stage_started,
                "structured_path": str(result.structured_path) if result.structured_path else None,
                "markdown_path": str(result.markdown_path) if result.markdown_path else None,
            }
        )

        risk_profile: dict[str, Any] = {}
        risk_error = ""
        stage_started = time.monotonic()
        try:
            risk_profile = analyze_pdf(source)
            self._write_json(raw_dir / "layout-risk-profile.json", risk_profile)
            risk_status = "COMPLETED"
        except Exception as exc:  # Keep the primary result usable if risk probing fails.
            risk_error = f"{type(exc).__name__}: {exc}"
            risk_status = "NEEDS_REVIEW"
            self._write_json(
                raw_dir / "layout-risk-profile.json",
                {"status": risk_status, "error": risk_error, "gold_used": False},
            )
        stages.append(
            {
                "name": "layout-and-risk-analysis",
                "status": risk_status,
                "elapsed_seconds": time.monotonic() - stage_started,
                "error": risk_error,
                "gold_used": False,
            }
        )

        plan: dict[str, Any]
        plan_started = time.monotonic()
        if risk_profile:
            plan = build_region_execution_plan(risk_profile)
        else:
            plan = {
                "schema_version": "falconest-pdf-region-execution-plan-1.0",
                "page_count": 0,
                "full_page_ocr_jobs": [],
                "page_audit_jobs": [],
                "region_jobs": [],
                "deferred_region_jobs": [],
                "unresolved_risks": [{"reason": "risk-profile-unavailable", "error": risk_error}],
                "summary": {"gold_used": False},
            }
        self._write_json(raw_dir / "region-execution-plan.json", plan)
        stages.append(
            {
                "name": "specialist-routing-plan",
                "status": "COMPLETED" if risk_profile else "NEEDS_REVIEW",
                "elapsed_seconds": time.monotonic() - plan_started,
                "summary": plan.get("summary", {}),
                "gold_used": False,
            }
        )

        crop_manifest: dict[str, Any]
        crop_started = time.monotonic()
        crop_error = ""
        try:
            crop_manifest = render_region_crops(
                source,
                plan,
                raw_dir / "region-crops",
                dpi=int(self.manifest.get("crop_dpi", 300)),
            )
            crop_status = "COMPLETED"
        except Exception as exc:
            crop_error = f"{type(exc).__name__}: {exc}"
            crop_manifest = {
                "status": "NEEDS_REVIEW",
                "rendered_regions": [],
                "rendered_count": 0,
                "error": crop_error,
                "gold_used": False,
            }
            crop_status = "NEEDS_REVIEW"
        self._write_json(raw_dir / "region-crops-manifest.json", crop_manifest)
        stages.append(
            {
                "name": "specialist-crop-materialization",
                "status": crop_status,
                "elapsed_seconds": time.monotonic() - crop_started,
                "rendered_count": crop_manifest.get("rendered_count", 0),
                "error": crop_error,
                "gold_used": False,
            }
        )

        workflow = {
            "schema_version": "falconest-hybrid-document-workflow-v1",
            "framework": self.manifest.get("framework"),
            "version": self.version,
            "execution_profile": self.execution_profile,
            "network_policy": self.network_policy,
            "source_pdf": str(source),
            "primary": {
                "framework": primary.manifest.get("framework"),
                "version": primary.version,
                "mode": self.manifest.get("primary_mode"),
            },
            "stages": stages,
            "fusion": {
                "status": "primary-plus-auditable-specialist-evidence",
                "automatic_crop_replacement": False,
                "reason": (
                    "Specialist recognition output must be scored on the same OmniDocBench "
                    "split before it can replace primary blocks."
                ),
            },
            "quality_gates": {
                "source_gold_used": False,
                "utf8": True,
                "primary_conversion_completed": True,
                "region_plan_completed": bool(risk_profile),
                "specialist_fusion_scored": False,
                "overall_status": "NEEDS_REVIEW",
            },
            "elapsed_seconds": time.monotonic() - started,
        }
        self._write_json(raw_dir / "workflow-manifest.json", workflow)
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=result.markdown_path,
            structured_path=result.structured_path,
            elapsed_seconds=time.monotonic() - started,
            command=["hybrid-workflow", primary.manifest.get("framework", "primary")],
        )
