from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import render_document_outputs
from pipeline.protocol import validate_document
from pipeline.routing.confidence import annotate_document_routes
from pipeline.validation.report import validate_run


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_object(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def build(source_run: Path, asset_manifest_path: Path, output_run: Path) -> dict[str, Any]:
    source_run = source_run.resolve()
    asset_manifest_path = asset_manifest_path.resolve()
    output_run = output_run.resolve()
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite candidate: {output_run}")

    document = copy.deepcopy(_read_object(source_run / "document.json"))
    run_manifest = copy.deepcopy(_read_object(source_run / "run.json"))
    asset_manifest = _read_object(asset_manifest_path)
    validate_document(document)
    by_id = {
        str(block.get("id")): block
        for block in document.get("blocks", [])
        if isinstance(block, dict)
    }

    shutil.copytree(source_run, output_run)
    fallback_root = output_run / "raw" / "formula-visual-fallback"
    fallback_root.mkdir(parents=True, exist_ok=True)
    selected: list[dict[str, Any]] = []
    for record in asset_manifest.get("records", []):
        if not isinstance(record, dict):
            continue
        block_id = str(record["block_id"])
        block = by_id.get(block_id)
        if block is None or block.get("type") != "formula":
            raise ValueError(f"Formula block not found: {block_id}")
        source_asset = asset_manifest_path.parent / str(record["asset"])
        destination = fallback_root / source_asset.name
        shutil.copy2(source_asset, destination)
        block["requires_review"] = True
        block["formula_visual_fallback"] = {
            "source_asset": f"formula-visual-fallback/{destination.name}",
            "sha256": str(record["sha256"]),
            "page": int(record["page"]),
            "dpi": int(asset_manifest["dpi"]),
            "pixel_width": int(record["pixel_width"]),
            "pixel_height": int(record["pixel_height"]),
            "alt": (
                f"源 PDF 第 {int(record['page'])} 页公式原貌图；"
                "自动 LaTeX 转录待复核"
            ),
            "selection_reason": (
                "residual-display-formula-failed-structure-or-strict-katex"
            ),
            "gold_used": False,
        }
        provenance = block.get("provenance")
        if isinstance(provenance, dict):
            provenance["formula_visual_fallback"] = (
                "source-pdf-crop-non-scoring-presentation-fallback"
            )
        narration = block.get("natural_language")
        if isinstance(narration, dict):
            narration["requires_review"] = True
        selected.append(
            {
                "block_id": block_id,
                "page": int(record["page"]),
                "asset": str(destination),
                "sha256": str(record["sha256"]),
                "gold_used": False,
            }
        )

    experiment_run_id = f"{document['run_id']}-formula-visual-fallback"
    document["run_id"] = experiment_run_id
    document["created_at"] = datetime.now(UTC).isoformat()
    recognition = document.get("recognition")
    if isinstance(recognition, dict):
        recognition["mode"] = (
            str(recognition.get("mode") or "")
            + "+source-formula-visual-fallback"
        )
    document["formula_visual_fallback"] = {
        "status": "EXPERIMENTAL_NOT_PROMOTED",
        "gold_used": False,
        "holdout_used": False,
        "asset_manifest": str(asset_manifest_path),
        "selected_count": len(selected),
        "selected": selected,
        "claim_boundary": (
            "Fallback crops establish source appearance in HTML, not exact "
            "LaTeX or mathematical semantics. Copyable LaTeX remains review-only."
        ),
    }
    annotate_document_routes(document)
    validate_document(document)

    _write_object(output_run / "document.json", document)
    run_manifest["run_id"] = experiment_run_id
    run_manifest["mode"] = document["recognition"]["mode"]
    _write_object(output_run / "run.json", run_manifest)
    render_document_outputs(document, output_run, output_run / "raw")
    source_pdf = Path(str(run_manifest["source"])).resolve()
    validation = validate_run(output_run, source_pdf)
    html_text = (output_run / "document.html").read_text(
        encoding="utf-8", errors="strict"
    )
    result = {
        "schema_version": "1.0",
        "status": "EXPERIMENTAL_NOT_PROMOTED",
        "source_run": str(source_run),
        "output_run": str(output_run),
        "run_id": experiment_run_id,
        "gold_used": False,
        "holdout_used": False,
        "promoted": False,
        "selected_count": len(selected),
        "selected": selected,
        "html": {
            "bytes": len(html_text.encode("utf-8")),
            "formula_visual_fallback_count": html_text.count(
                'class="formula-visual-fallback"'
            ),
            "review_only_copy_count": html_text.count(
                'data-copy-confidence="review-only"'
            ),
            "unicode_replacement_characters": html_text.count("\ufffd"),
            "external_http_references": len(
                re.findall(r'''(?:src|href)=["']https?://''', html_text)
            ),
        },
        "validation_summary": validation["summary"],
        "validation_metrics": {
            key: validation["metrics"].get(key)
            for key in (
                "formula_count",
                "formula_structural_failures",
                "katex_failures",
                "katex_pass_rate",
            )
        },
        "routing": copy.deepcopy(document["routing"]),
        "claim_boundary": document["formula_visual_fallback"]["claim_boundary"],
    }
    _write_object(output_run / "formula-visual-fallback-experiment.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_run", type=Path)
    parser.add_argument("asset_manifest", type=Path)
    parser.add_argument("output_run", type=Path)
    args = parser.parse_args()
    result = build(args.source_run, args.asset_manifest, args.output_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
