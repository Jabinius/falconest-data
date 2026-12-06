from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from pipeline.adapters.base import ConversionResult, FrameworkAdapter
from pipeline.adapters.docling import DoclingAdapter
from pipeline.adapters.native_pdf_object import (
    NativePdfObjectAdapter,
    render_pdf_facsimile,
)
from pipeline.adapters.opendataloader import OpenDataLoaderAdapter
from pipeline.adapters.paddleocr_vl import PaddleOCRVLAdapter
from pipeline.routing.pdf_region_risk import analyze_pdf


class ResilientLocalPdfAdapter(FrameworkAdapter):
    """Use a versioned semantic primary with auditable local fallbacks."""

    def _opendataloader(self) -> OpenDataLoaderAdapter:
        return OpenDataLoaderAdapter(
            version="2.5.0",
            manifest_path=(
                self.project_root
                / "frameworks"
                / "opendataloader-pdf"
                / "versions"
                / "2.5.0"
                / "manifest.json"
            ),
        )

    def _docling_primary(self) -> DoclingAdapter:
        return DoclingAdapter(
            version="2.115.0",
            manifest_path=(
                self.project_root
                / "frameworks"
                / "docling"
                / "versions"
                / "2.115.0"
                / "manifest.json"
            ),
        )

    def _uses_docling_primary(self) -> bool:
        return self.version == "1.6.0"

    def _uses_adaptive_document_route(self) -> bool:
        return self.version in {"1.7.0", "1.8.0"}

    def _uses_scan_paddle_primary(self) -> bool:
        return self.version == "1.8.0"

    def _select_docling_primary(
        self,
        mode: str,
        scan_profile: dict[str, Any],
        scan_profile_error: str,
    ) -> bool:
        if self._uses_docling_primary():
            return True
        if not self._uses_adaptive_document_route() or mode != "adaptive-document-type-route":
            return False
        if self._uses_scan_paddle_primary():
            # v1.7's editable-character gate was falsified by the sealed XFUND
            # round: every Docling page was non-empty, while strict span recall
            # was only 19.37%. v1.8 therefore keeps Docling only as a failure
            # closure when the source probe itself is unavailable. Scan-like
            # pages use the independently measured Paddle path as the primary.
            return bool(scan_profile_error)
        # Fail closed toward the semantic visual path when the Gold-free text-layer
        # probe is unavailable. A single scan-like page keeps every page in scope and
        # selects Docling for the whole document until region-level Docling execution
        # is implemented and measured.
        return bool(scan_profile_error) or bool(
            scan_profile.get("scan_candidate_pages", [])
        )

    @staticmethod
    def _docling_editable_page_profile(
        structured_path: Path | None,
        scan_candidate_pages: list[int],
        *,
        minimum_characters: int = 20,
    ) -> dict[str, Any]:
        """Detect Docling pages that contain no usable editable body content."""
        if structured_path is None or not structured_path.is_file():
            raise FileNotFoundError("Docling structured result is unavailable")
        value = json.loads(structured_path.read_text(encoding="utf-8", errors="strict"))
        if not isinstance(value, dict):
            raise TypeError("Docling structured result must be an object")
        characters: dict[int, int] = {
            int(page): 0 for page in scan_candidate_pages if int(page) > 0
        }
        for item in value.get("texts", []):
            if not isinstance(item, dict):
                continue
            # Formula renderability is checked separately and cannot stand in for
            # natural-language OCR coverage on a scanned form or document page.
            if str(item.get("label") or "") == "formula":
                continue
            if str(item.get("content_layer") or "body") != "body":
                continue
            text = str(item.get("text") or item.get("orig") or "")
            count = len("".join(text.split()))
            for provenance in item.get("prov", []):
                if not isinstance(provenance, dict):
                    continue
                page = int(provenance.get("page_no") or 0)
                if page in characters:
                    characters[page] += count
                    break
        for item in value.get("tables", []):
            if not isinstance(item, dict):
                continue
            cells = item.get("data", {}).get("table_cells", [])
            table_text = " ".join(
                str(cell.get("text") or "")
                for cell in cells
                if isinstance(cell, dict)
            )
            count = len("".join(table_text.split()))
            for provenance in item.get("prov", []):
                if not isinstance(provenance, dict):
                    continue
                page = int(provenance.get("page_no") or 0)
                if page in characters:
                    characters[page] += count
                    break
        failed = sorted(
            page for page, count in characters.items() if count < minimum_characters
        )
        return {
            "method": "docling-body-text-and-table-cell-character-count",
            "threshold_characters": minimum_characters,
            "scan_candidate_pages": sorted(characters),
            "editable_characters_per_page": {
                str(page): characters[page] for page in sorted(characters)
            },
            "failed_pages": failed,
            "passed_pages": sorted(set(characters) - set(failed)),
            "gold_used": False,
            "claim_boundary": (
                "Editable-content coverage detects empty/image-only output; it does not "
                "prove that recognized text or table semantics are correct."
            ),
        }

    @staticmethod
    def _whole_document_specialist_budget(
        *,
        page_count: int,
        elapsed_seconds: float,
        hard_seconds_per_page: float = 18.0,
        reserve_ratio: float = 0.10,
        paddle_seconds_per_page: float = 4.0,
    ) -> dict[str, Any]:
        hard = page_count * hard_seconds_per_page
        reserve = hard * reserve_ratio
        predicted = page_count * paddle_seconds_per_page
        conservative = elapsed_seconds + reserve + predicted
        return {
            "hard_seconds": hard,
            "elapsed_before_specialist_seconds": elapsed_seconds,
            "reserve_seconds": reserve,
            "predicted_specialist_seconds": predicted,
            "conservative_total_seconds": conservative,
            "allowed": conservative <= hard,
            "gold_used": False,
        }

    def _primary(self) -> OpenDataLoaderAdapter | DoclingAdapter:
        return self._docling_primary() if self._uses_docling_primary() else self._opendataloader()

    def _fallback(self) -> NativePdfObjectAdapter:
        return NativePdfObjectAdapter(
            version="1.0.0",
            manifest_path=(
                self.project_root
                / "frameworks"
                / "native-pdf-object"
                / "versions"
                / "1.0.0"
                / "manifest.json"
            ),
        )

    def _formula_specialist(self) -> PaddleOCRVLAdapter:
        return PaddleOCRVLAdapter(
            version="3.7.0",
            manifest_path=(
                self.project_root
                / "frameworks"
                / "paddleocr-vl"
                / "versions"
                / "3.7.0"
                / "manifest.json"
            ),
        )

    @staticmethod
    def _risk_pages(profile: dict[str, Any]) -> tuple[list[int], set[str]]:
        risk_names = {
            "scan_or_missing_text_layer",
            "tiny_text",
            "table_structure",
            "multi_column_order",
            "formula_structure",
            "text_extractor_disagreement",
            "dense_tiny_raster",
        }
        pages = sorted(
            {
                int(page.get("page") or 0)
                for page in profile.get("pages", [])
                if isinstance(page, dict)
                and int(page.get("page") or 0) > 0
                and any(
                    bool(page.get("risks", {}).get(name)) for name in risk_names
                )
            }
        )
        return pages, risk_names

    def doctor(self) -> dict[str, Any]:
        primary = self._primary().doctor()
        adaptive_docling = (
            self._docling_primary().doctor()
            if self._uses_adaptive_document_route()
            else None
        )
        fallback = self._fallback().doctor()
        specialist = self._formula_specialist().doctor(mode="paddle-vl-vllm")
        return {
            "framework": "resilient-local-pdf",
            "version": self.version,
            "ok": bool(fallback.get("ok")),
            "offline": True,
            "primary": primary,
            "adaptive_docling": adaptive_docling,
            "fallback": fallback,
            "formula_specialist": specialist,
            "degraded": not bool(primary.get("ok")),
            "primary_policy": (
                "docling-2.115-semantic-primary"
                if self._uses_docling_primary()
                else "gold-free-scan-paddle-primary-docling-failure-closure"
                if self._uses_scan_paddle_primary()
                else "gold-free-document-type-route-docling-scan-opendataloader-born-digital"
                if self._uses_adaptive_document_route()
                else "opendataloader-2.5-deterministic-primary"
            ),
        }

    @staticmethod
    def _native_text_profile(
        source: Path,
        *,
        minimum_characters: int = 20,
    ) -> dict[str, Any]:
        """Classify pages without using converter output or benchmark Gold."""
        reader = PdfReader(str(source))
        per_page: list[dict[str, Any]] = []
        scan_pages: list[int] = []
        for page_number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            characters = len("".join(text.split()))
            is_scan_candidate = characters < minimum_characters
            if is_scan_candidate:
                scan_pages.append(page_number)
            per_page.append(
                {
                    "page": page_number,
                    "native_text_characters": characters,
                    "scan_candidate": is_scan_candidate,
                }
            )
        page_count = len(per_page)
        return {
            "method": "pypdf-native-text-character-count",
            "threshold_characters": minimum_characters,
            "page_count": page_count,
            "scan_candidate_pages": scan_pages,
            "scan_page_ratio": len(scan_pages) / page_count if page_count else 0.0,
            "per_page": per_page,
            "gold_used": False,
            "claim_boundary": (
                "Low native-text coverage is a routing signal, not proof that a page "
                "is scanned or that OCR output is semantically correct."
            ),
        }

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        if mode not in self.manifest["modes"]:
            raise ValueError(f"Unsupported resilient PDF mode: {mode}")
        health = self.doctor()
        if not health["ok"]:
            raise RuntimeError("Portable native PDF fallback is unavailable")
        raw_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        primary_error = ""
        selected = ""
        specialist_error = ""
        specialist_result: ConversionResult | None = None
        scan_specialist_error = ""
        scan_specialist_result: ConversionResult | None = None
        scan_docling_fallback_error = ""
        scan_docling_fallback_result: ConversionResult | None = None
        scan_profile_error = ""
        scan_profile: dict[str, Any] = {}
        region_risk_error = ""
        region_risk_profile: dict[str, Any] = {}
        docling_editable_profile_error = ""
        docling_editable_profile: dict[str, Any] = {}
        specialist_budget: dict[str, Any] = {}
        try:
            scan_profile = self._native_text_profile(source)
        except Exception as exc:
            scan_profile_error = f"{type(exc).__name__}: {exc}"
        use_docling_primary = self._select_docling_primary(
            mode, scan_profile, scan_profile_error
        )
        if mode == "semantic-first-risk-page-fusion" or (
            mode == "adaptive-document-type-route" and not use_docling_primary
        ):
            try:
                region_risk_profile = analyze_pdf(source)
            except Exception as exc:
                region_risk_error = f"{type(exc).__name__}: {exc}"

        facsimile = render_pdf_facsimile(source, raw_dir)
        (raw_dir / "facsimile-manifest.json").write_text(
            json.dumps(facsimile, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        if region_risk_profile:
            (raw_dir / "region-risk-profile.json").write_text(
                json.dumps(region_risk_profile, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )

        primary_result: ConversionResult | None = None
        try:
            primary_mode = (
                "standard-accurate"
                if use_docling_primary
                else "local-fast"
            )
            primary_adapter = (
                self._docling_primary()
                if use_docling_primary
                else self._opendataloader()
            )
            primary_result = primary_adapter.convert(
                source,
                raw_dir / (
                    "docling-primary"
                    if use_docling_primary
                    else "opendataloader"
                ),
                primary_mode,
            )
            if mode in {
                "semantic-first-formula-specialist",
                "docling-primary-formula-specialist",
            }:
                try:
                    specialist_result = self._formula_specialist().convert(
                        source,
                        raw_dir / "paddle-formula-specialist",
                        "paddle-vl-vllm",
                    )
                except Exception as exc:
                    specialist_error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:
            primary_error = f"{type(exc).__name__}: {exc}"

        scan_ratio = float(scan_profile.get("scan_page_ratio") or 0.0)
        risk_pages, risk_names = self._risk_pages(region_risk_profile)
        page_count = int(scan_profile.get("page_count") or 0)
        if (
            mode == "adaptive-document-type-route"
            and use_docling_primary
            and primary_result is not None
        ):
            try:
                docling_editable_profile = self._docling_editable_page_profile(
                    primary_result.structured_path,
                    list(scan_profile.get("scan_candidate_pages", [])),
                )
            except Exception as exc:
                docling_editable_profile_error = f"{type(exc).__name__}: {exc}"
            specialist_budget = self._whole_document_specialist_budget(
                page_count=page_count,
                elapsed_seconds=time.monotonic() - started,
            )
        docling_failed_pages = list(
            docling_editable_profile.get("failed_pages", [])
        )
        scan_specialist_requested = (
            mode == "semantic-first-scan-document-fallback" and scan_ratio >= 0.8
        ) or (
            mode == "semantic-first-page-fusion" and scan_ratio > 0.0
        ) or (
            mode == "semantic-first-risk-page-fusion" and bool(risk_pages)
        ) or (
            mode == "adaptive-document-type-route"
            and self._uses_scan_paddle_primary()
            and scan_ratio > 0.0
        ) or (
            mode == "adaptive-document-type-route"
            and not use_docling_primary
            and bool(risk_pages)
        ) or (
            mode == "adaptive-document-type-route"
            and use_docling_primary
            and bool(docling_failed_pages)
            and bool(specialist_budget.get("allowed"))
        )
        if scan_specialist_requested and (
            not use_docling_primary or mode == "adaptive-document-type-route"
        ):
            try:
                scan_specialist_result = self._formula_specialist().convert(
                    source,
                    raw_dir / "paddle-scan-specialist",
                    "paddle-vl-vllm",
                )
            except Exception as exc:
                scan_specialist_error = f"{type(exc).__name__}: {exc}"
        if (
            mode == "adaptive-document-type-route"
            and self._uses_scan_paddle_primary()
            and scan_ratio > 0.0
            and scan_specialist_result is None
        ):
            try:
                scan_docling_fallback_result = self._docling_primary().convert(
                    source,
                    raw_dir / "docling-scan-fallback",
                    "standard-accurate",
                )
            except Exception as exc:
                scan_docling_fallback_error = f"{type(exc).__name__}: {exc}"

        fusion_pages = (
            docling_failed_pages
            if mode == "adaptive-document-type-route" and use_docling_primary
            else risk_pages
            if mode in {"semantic-first-risk-page-fusion", "adaptive-document-type-route"}
            else list(scan_profile.get("scan_candidate_pages", []))
        )
        page_fusion_completed = bool(
            mode
            in {
                "semantic-first-page-fusion",
                "semantic-first-risk-page-fusion",
                "adaptive-document-type-route",
            }
            and scan_specialist_result is not None
            and primary_result is not None
            and fusion_pages
            and len(fusion_pages) < page_count
        )
        if page_fusion_completed:
            selected = "hybrid-page-fusion"
            result = primary_result
        elif scan_specialist_result is not None:
            selected = "paddleocr-vl"
            result = scan_specialist_result
        elif scan_docling_fallback_result is not None:
            selected = "docling-scan-fallback"
            result = scan_docling_fallback_result
        elif primary_result is not None:
            selected = (
                "docling"
                if use_docling_primary
                else "opendataloader-pdf"
            )
            result = primary_result
        elif use_docling_primary:
            try:
                result = self._opendataloader().convert(
                    source,
                    raw_dir / "opendataloader-fallback",
                    "local-fast",
                )
                selected = "opendataloader-pdf-fallback"
            except Exception as exc:
                primary_error = (
                    f"{primary_error}; opendataloader fallback: "
                    f"{type(exc).__name__}: {exc}"
                ).strip("; ")
                selected = "native-pdf-object"
                result = self._fallback().convert(
                    source,
                    raw_dir,
                    "born-digital-safe",
                )
        else:
            selected = "native-pdf-object"
            result = self._fallback().convert(
                source,
                raw_dir,
                "born-digital-safe",
            )
        route = {
            "schema_version": (
                "resilient-local-pdf-route-v5"
                if self._uses_scan_paddle_primary()
                else "resilient-local-pdf-route-v4"
                if self._uses_adaptive_document_route()
                else "resilient-local-pdf-route-v3"
            ),
            "policy": (
                "gold-free-scan-paddle-primary-opendataloader-native-docling-failure-closure"
                if mode == "adaptive-document-type-route" and self._uses_scan_paddle_primary()
                else "gold-free-document-type-route-docling-if-any-scan-page-else-risk-page-paddle-plus-opendataloader"
                if mode == "adaptive-document-type-route"
                else
                "docling-semantic-primary-plus-review-only-paddle-formula-candidates-else-opendataloader-else-native-object"
                if mode == "docling-primary-formula-specialist"
                else "docling-semantic-primary-else-opendataloader-else-native-object"
                if mode == "docling-primary-safe-fallback"
                else "opendataloader-plus-paddle-formula-specialist-else-native-object"
                if mode == "semantic-first-formula-specialist"
                else (
                    "pdf-region-risk-then-paddle-risk-pages-plus-opendataloader-low-risk-pages"
                    if mode == "semantic-first-risk-page-fusion"
                    else "native-text-profile-then-paddle-per-scan-page-plus-opendataloader-native-pages"
                    if mode == "semantic-first-page-fusion"
                    else "native-text-profile-then-paddle-whole-document-for-mostly-scan-else-opendataloader-else-native-object"
                    if mode == "semantic-first-scan-document-fallback"
                    else "opendataloader-process-success-else-native-object"
                )
            ),
            "selected": selected,
            "primary": (
                "docling@2.115.0/standard-accurate"
                if use_docling_primary
                else "opendataloader-pdf@2.5.0/local-fast"
            ),
            "fallback": (
                "opendataloader-pdf@2.5.0/local-fast -> "
                "native-pdf-object@1.0.0/born-digital-safe"
                if use_docling_primary
                else "native-pdf-object@1.0.0/born-digital-safe"
            ),
            "primary_error": primary_error,
            "gold_used": False,
            "semantic_candidate_replacement": False,
            "formula_specialist_requested": mode
            in {
                "semantic-first-formula-specialist",
                "docling-primary-formula-specialist",
            },
            "formula_specialist_completed": specialist_result is not None,
            "formula_specialist_error": specialist_error,
            "formula_specialist": "paddleocr-vl@3.7.0/paddle-vl-vllm",
            "scan_profile": scan_profile,
            "scan_profile_error": scan_profile_error,
            "docling_editable_page_profile": docling_editable_profile,
            "docling_editable_page_profile_error": docling_editable_profile_error,
            "docling_failed_pages": docling_failed_pages,
            "docling_failure_specialist_budget": specialist_budget,
            "docling_failure_specialist_deferred_pages": (
                docling_failed_pages
                if docling_failed_pages and not specialist_budget.get("allowed")
                else []
            ),
            "adaptive_document_route": self._uses_adaptive_document_route(),
            "adaptive_docling_selected": use_docling_primary,
            "adaptive_rule": (
                "docling-whole-document-if-any-page-has-fewer-than-20-native-nonspace-characters; "
                "if Docling then leaves scan pages with fewer than 20 editable body/table "
                "characters, use budget-gated Paddle whole-document inference and fuse only "
                "failed pages; otherwise use opendataloader plus Paddle on Gold-free risk pages"
                if self._uses_adaptive_document_route()
                else ""
            ),
            "region_risk_profile": region_risk_profile,
            "region_risk_error": region_risk_error,
            "region_risk_pages": risk_pages,
            "region_risk_names": sorted(risk_names),
            "scan_specialist_requested": scan_specialist_requested,
            "scan_specialist_completed": scan_specialist_result is not None,
            "scan_specialist_error": scan_specialist_error,
            "scan_specialist": "paddleocr-vl@3.7.0/paddle-vl-vllm",
            "scan_docling_fallback_requested": bool(
                mode == "adaptive-document-type-route"
                and self._uses_scan_paddle_primary()
                and scan_ratio > 0.0
                and scan_specialist_result is None
            ),
            "scan_docling_fallback_completed": scan_docling_fallback_result is not None,
            "scan_docling_fallback_error": scan_docling_fallback_error,
            "whole_document_paddle_threshold": 0.8,
            "page_fusion_requested": mode
            in {
                "semantic-first-page-fusion",
                "semantic-first-risk-page-fusion",
                "adaptive-document-type-route",
            },
            "page_fusion_completed": page_fusion_completed,
            "page_fusion_pages": fusion_pages
            if page_fusion_completed
            else [],
            "page_fusion_primary": (
                "docling@2.115.0/standard-accurate"
                if use_docling_primary
                else "opendataloader-pdf@2.5.0/local-fast"
            ),
            "claim_boundary": (
                "Routing uses only Gold-free source-PDF signals. Risk-page mode considers "
                "cross-extractor disagreement, tiny text, tables, columns, formulas and missing "
                "text layers. Adaptive v1.8 sends scan-like pages to Paddle first and invokes "
                "Docling only if that scan specialist fails; reliable born-digital pages retain "
                "the object path. Adaptive v1.7 instead sends the whole document to Docling "
                "when any page is scan-like, then budget-gates a Paddle fallback only for "
                "Docling pages with no editable body/table content. Its born-digital branch "
                "still substitutes complete risk pages through Paddle rather than true regions. "
                "Successful routing still requires semantic and visual evaluation."
            ),
        }
        (raw_dir / "conversion-route.json").write_text(
            json.dumps(route, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return ConversionResult(
            raw_result_dir=raw_dir,
            markdown_path=result.markdown_path,
            structured_path=result.structured_path,
            elapsed_seconds=time.monotonic() - started,
            command=["resilient-local-pdf", selected],
        )
