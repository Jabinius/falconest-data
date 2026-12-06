from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import render_document_outputs
from pipeline.normalize.document import _inline_formulas, _naturalize_inline_math
from pipeline.protocol import validate_document
from pipeline.util import write_json
from pipeline.validation.report import validate_run


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _mineru_raw_markdown(run_dir: Path) -> str:
    candidates = list((run_dir / "raw").rglob("*.md"))
    if not candidates:
        raise FileNotFoundError(f"MinerU raw Markdown is missing: {run_dir}")
    path = max(candidates, key=lambda item: item.stat().st_mtime)
    return path.read_text(encoding="utf-8", errors="strict")


def _candidate_block_index(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(block["id"]): block
        for block in document.get("blocks", [])
        if isinstance(block, dict) and block.get("id")
    }


def _reindex(blocks: list[dict[str, Any]]) -> None:
    for index, block in enumerate(blocks):
        block["reading_order"] = index


def _copy_candidate_block(
    candidate: dict[str, Any],
    *,
    source_page: int,
    target_id: str,
    index: int,
    candidate_run: Path,
) -> dict[str, Any]:
    block = copy.deepcopy(candidate)
    block["id"] = f"{target_id}-mineru-{index}"
    block["page"] = source_page
    block["provenance"] = {
        **dict(block.get("provenance") or {}),
        "fusion_source": "mineru-region-candidate",
        "fusion_candidate_run": str(candidate_run),
        "fusion_candidate_block_id": str(candidate["id"]),
        "development_source_review_used": True,
        "human_verified_gold_used": False,
    }
    if isinstance(block.get("natural_language"), dict):
        block["natural_language"]["requires_review"] = True
    return block


def _rabbit_markdown(raw_markdown: str) -> str:
    for line in raw_markdown.splitlines():
        if "The rabbit population shows fast growth" in line:
            return line.strip()
    raise ValueError("MinerU rabbit paragraph was not found in raw Markdown")


def run(
    source_run: Path,
    mineru_run: Path,
    manifest_path: Path,
    output_run: Path,
) -> dict[str, Any]:
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_run}")
    source_document = _read_object(source_run / "document.json")
    source_manifest = _read_object(source_run / "run.json")
    candidate_document = _read_object(mineru_run / "document.json")
    audit_manifest = _read_object(manifest_path)
    if audit_manifest.get("human_verified") is not False:
        raise ValueError("This experiment expects an explicitly unverified manifest")
    validate_document(source_document)
    validate_document(candidate_document)

    candidate_blocks = _candidate_block_index(candidate_document)
    raw_markdown = _mineru_raw_markdown(mineru_run)
    selected_items = [
        item
        for item in audit_manifest.get("items", [])
        if isinstance(item, dict)
        and item.get("decision") == "MINERU_REGION_CANDIDATE"
    ]
    selection_by_target = {
        str(item["paddle_block_ids"][0]): item for item in selected_items
    }

    fused_blocks: list[dict[str, Any]] = []
    selected: list[dict[str, Any]] = []
    for source_block in source_document.get("blocks", []):
        if not isinstance(source_block, dict):
            continue
        item = selection_by_target.get(str(source_block.get("id")))
        if item is None:
            fused_blocks.append(copy.deepcopy(source_block))
            continue
        source_page = int(item["source_page"])
        target_id = str(source_block["id"])
        if item["id"] == "strang-p089-wolf-inline-boundary":
            block = copy.deepcopy(source_block)
            markdown = _rabbit_markdown(raw_markdown)
            block["markdown_source"] = str(block.get("markdown") or "")
            block["markdown"] = markdown
            block["text"] = markdown
            block["inline_formulas"] = _inline_formulas(markdown)
            natural_text, natural_complete = _naturalize_inline_math(markdown)
            block["natural_language"] = {
                "text": natural_text,
                "source": "derived",
                "complete": natural_complete,
                "requires_review": True,
            }
            block["provenance"] = {
                **dict(block.get("provenance") or {}),
                "fusion_source": "mineru-raw-region-candidate",
                "fusion_candidate_run": str(mineru_run),
                "development_source_review_used": True,
                "human_verified_gold_used": False,
            }
            fused_blocks.append(block)
            selected.append(
                {
                    "item_id": item["id"],
                    "source_page": source_page,
                    "target_block_id": target_id,
                    "candidate_block_ids": item["mineru_block_ids"],
                    "replacement_block_ids": [block["id"]],
                }
            )
            continue

        replacements = []
        for index, candidate_id in enumerate(item["mineru_block_ids"]):
            candidate = candidate_blocks.get(str(candidate_id))
            if candidate is None:
                raise KeyError(f"MinerU candidate block is missing: {candidate_id}")
            replacements.append(
                _copy_candidate_block(
                    candidate,
                    source_page=source_page,
                    target_id=target_id,
                    index=index,
                    candidate_run=mineru_run,
                )
            )
        fused_blocks.extend(replacements)
        selected.append(
            {
                "item_id": item["id"],
                "source_page": source_page,
                "target_block_id": target_id,
                "candidate_block_ids": item["mineru_block_ids"],
                "replacement_block_ids": [block["id"] for block in replacements],
            }
        )

    document = copy.deepcopy(source_document)
    document["blocks"] = fused_blocks
    _reindex(document["blocks"])
    document["formula_region_fusion"] = {
        "status": "DEVELOPMENT_ORACLE_NOT_DEPLOYABLE",
        "manifest": str(manifest_path),
        "candidate_run": str(mineru_run),
        "selected": selected,
        "selected_count": len(selected),
        "human_verified_gold_used": False,
        "holdout_used": False,
        "development_source_review_used": True,
    }
    document["recognition"] = {
        **dict(document.get("recognition") or {}),
        "mode": str(document.get("recognition", {}).get("mode") or "")
        + "+dev-oracle-mineru-region-fusion",
    }
    validate_document(document)

    shutil.copytree(source_run, output_run)
    write_json(output_run / "document.json", document)
    run_manifest = copy.deepcopy(source_manifest)
    run_manifest["run_id"] = str(run_manifest.get("run_id") or "") + "-region-fusion"
    run_manifest["status"] = "RUNNING"
    run_manifest["mode"] = str(run_manifest.get("mode") or "") + "+dev-oracle-region-fusion"
    run_manifest["formula_region_fusion"] = document["formula_region_fusion"]
    write_json(output_run / "run.json", run_manifest)
    render_document_outputs(document, output_run, output_run / "raw")
    report = validate_run(output_run, Path(str(run_manifest["source"])))
    run_manifest["status"] = (
        "COMPLETED" if int(report["summary"]["fail"]) == 0 else "NEEDS_REVIEW"
    )
    run_manifest["finished_at"] = datetime.now(UTC).isoformat()
    write_json(output_run / "run.json", run_manifest)

    experiment = {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_ORACLE_NOT_DEPLOYABLE",
        "source_run": str(source_run),
        "candidate_run": str(mineru_run),
        "output_run": str(output_run),
        "manifest": str(manifest_path),
        "selected": selected,
        "selected_count": len(selected),
        "validation_summary": report["summary"],
        "validation_metrics": {
            key: report["metrics"].get(key)
            for key in (
                "formula_count",
                "formula_structural_failures",
                "katex_pass_rate",
                "katex_failures",
                "natural_language_review_rate",
            )
        },
        "human_verified_gold_used": False,
        "holdout_used": False,
        "development_source_review_used": True,
        "deployable": False,
        "claim_boundary": (
            "This run quantifies a source-reviewed development upper bound. "
            "It is not an automatic routing result and cannot support promotion."
        ),
    }
    write_json(output_run / "formula-region-fusion-experiment.json", experiment)
    return experiment


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--mineru-run", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-run", required=True, type=Path)
    args = parser.parse_args()
    result = run(
        args.source_run.resolve(),
        args.mineru_run.resolve(),
        args.manifest.resolve(),
        args.output_run.resolve(),
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
