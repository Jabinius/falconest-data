from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from pipeline.export.unified import render_document_outputs
from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document
from pipeline.util import read_json, write_json
from pipeline.validation.report import validate_run


def normalization_inputs(
    run: dict[str, object], raw_root: Path
) -> tuple[Path | None, Path | None]:
    framework = str(run["framework"])
    if framework == "mineru":
        structured_candidates = list(raw_root.rglob("*_content_list_v2.json"))
        if not structured_candidates:
            structured_candidates = list(raw_root.rglob("*_content_list.json"))
    elif framework == "paddleocr-vl":
        structured_candidates = list(raw_root.rglob("_falconest_paddle_pages.json"))
        if not structured_candidates:
            structured_candidates = [
                path
                for path in raw_root.rglob("*.json")
                if not path.name.endswith(".meta.json")
            ]
    elif framework == "rapidocr":
        structured_candidates = list(raw_root.rglob("_falconest_rapidocr_pages.json"))
    elif framework == "native-pdf-layout":
        structured_candidates = list(
            raw_root.rglob("_falconest_native_pdf_layout_pages.json")
        )
    elif framework == "native-ocr-hybrid":
        structured_candidates = list(
            raw_root.rglob("_falconest_native_ocr_hybrid_pages.json")
        )
    elif framework == "resilient-local-pdf":
        route = read_json(raw_root / "conversion-route.json")
        selected = str(route.get("selected") or "") if isinstance(route, dict) else ""
        if selected == "opendataloader-pdf":
            structured_candidates = list((raw_root / "opendataloader").glob("*.json"))
        elif selected == "paddleocr-vl":
            structured_candidates = list(
                (raw_root / "paddle-scan-specialist").rglob(
                    "_falconest_paddle_pages.json"
                )
            )
        elif selected == "hybrid-page-fusion":
            page_fusion_primary = str(route.get("page_fusion_primary") or "")
            structured_candidates = (
                list((raw_root / "docling-primary").glob("*.json"))
                if page_fusion_primary.startswith("docling@")
                else list((raw_root / "opendataloader").glob("*.json"))
            )
        else:
            structured_candidates = [
                path
                for path in [raw_root / "native-pdf-object.json"]
                if path.is_file()
            ]
    else:
        structured_candidates = [
            path
            for path in raw_root.rglob("*.json")
            if not path.name.endswith(".meta.json")
        ]
    structured = max(
        structured_candidates,
        key=lambda path: path.stat().st_mtime,
        default=None,
    )

    if framework == "resilient-local-pdf":
        route = read_json(raw_root / "conversion-route.json")
        selected = str(route.get("selected") or "") if isinstance(route, dict) else ""
        if selected in {"opendataloader-pdf", "hybrid-page-fusion"}:
            page_fusion_primary = str(route.get("page_fusion_primary") or "")
            markdown_candidates = (
                list((raw_root / "docling-primary").glob("*.md"))
                if selected == "hybrid-page-fusion"
                and page_fusion_primary.startswith("docling@")
                else list((raw_root / "opendataloader").glob("*.md"))
            )
        elif selected == "paddleocr-vl":
            markdown_candidates = list(
                (raw_root / "paddle-scan-specialist").rglob(
                    "_falconest_paddle_pages.md"
                )
            )
        else:
            markdown_candidates = [raw_root / "native-pdf-object.md"]
        markdown_candidates = [path for path in markdown_candidates if path.is_file()]
    else:
        markdown_candidates = (
            list(raw_root.rglob("_falconest_paddle_pages.md"))
            if framework == "paddleocr-vl"
            else list(raw_root.rglob("_falconest_rapidocr_pages.md"))
            if framework == "rapidocr"
            else list(raw_root.rglob("_falconest_native_pdf_layout_pages.md"))
            if framework == "native-pdf-layout"
            else list(raw_root.rglob("_falconest_native_ocr_hybrid_pages.md"))
            if framework == "native-ocr-hybrid"
            else []
        )
    if not markdown_candidates:
        markdown_candidates = list(raw_root.rglob("*.md"))
    markdown = max(
        markdown_candidates,
        key=lambda path: path.stat().st_mtime,
        default=None,
    )
    return structured, markdown


def renormalize(run_dir: Path) -> dict[str, object]:
    run = read_json(run_dir / "run.json")
    if not isinstance(run, dict):
        raise RuntimeError(f"Run metadata is missing: {run_dir}")
    source = Path(str(run["source"])).resolve()
    raw_root = run_dir / "raw"
    structured, markdown = normalization_inputs(run, raw_root)
    document = normalize_document(
        source=source,
        framework=str(run["framework"]),
        version=str(run["version"]),
        mode=str(run["mode"]),
        structured_path=structured,
        markdown_path=markdown,
        elapsed_seconds=float(run.get("elapsed_seconds") or 0),
        run_id=str(run["run_id"]),
        raw_root=raw_root,
    )
    validate_document(document)
    write_json(run_dir / "document.json", document)
    render_document_outputs(document, run_dir, raw_root)
    report = validate_run(run_dir, source)
    semantic_review = (
        report.get("semantic_risk_probe", {}).get("status") == "NEEDS_REVIEW"
    )
    run["status"] = (
        "COMPLETED"
        if int(report["summary"]["fail"]) == 0 and not semantic_review
        else "NEEDS_REVIEW"
    )
    run["renormalized_at"] = datetime.now(UTC).isoformat()
    write_json(run_dir / "run.json", run)
    return {
        "run_id": run["run_id"],
        "status": run["status"],
        "blocks": len(document["blocks"]),
        "validation": report["summary"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-renormalize")
    parser.add_argument("run_dir", type=Path)
    arguments = parser.parse_args()
    result = renormalize(arguments.run_dir.resolve())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
