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
from pipeline.validation.report import validate_run
from operations.tools.run_formula_syntax_repair import (
    _mixed_inline_delimiter_candidates,
    _paired_inline_parenthesis_candidates,
    _repair_candidate,
    _validate,
)


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_object(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def run(
    source_run: Path,
    output_run: Path,
    *,
    node_executable: str,
) -> dict[str, Any]:
    source_run = source_run.resolve()
    output_run = output_run.resolve()
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_run}")
    document = copy.deepcopy(_read_object(source_run / "document.json"))
    run_manifest = copy.deepcopy(_read_object(source_run / "run.json"))
    validate_document(document)

    candidates: list[dict[str, Any]] = []
    inline_candidates: list[dict[str, Any]] = []
    validation_inputs: list[dict[str, str]] = []
    for block in document.get("blocks", []):
        if not isinstance(block, dict):
            continue
        if block.get("type") != "formula":
            markdown = block.get("markdown")
            if not isinstance(markdown, str):
                continue
            delimiter_candidates = [
                *_mixed_inline_delimiter_candidates(markdown),
                *_paired_inline_parenthesis_candidates(markdown),
            ]
            delimiter_candidates.sort(key=lambda item: int(item["start"]))
            for index, candidate in enumerate(delimiter_candidates):
                candidate_id = f"{block['id']}:inline:{index}"
                validation_inputs.append(
                    {"id": candidate_id, "latex": str(candidate["latex"])}
                )
                inline_candidates.append(
                    {
                        **candidate,
                        "id": candidate_id,
                        "block_id": str(block["id"]),
                        "page": int(block["page"]),
                        "block": block,
                    }
                )
            continue
        latex = str(block.get("latex") or "")
        repaired, transforms = _repair_candidate(latex)
        if not transforms or repaired == latex:
            continue
        block_id = str(block["id"])
        validation_inputs.extend(
            [
                {"id": f"{block_id}:original", "latex": latex},
                {"id": f"{block_id}:repaired", "latex": repaired},
            ]
        )
        candidates.append(
            {
                "block_id": block_id,
                "page": int(block["page"]),
                "original_latex": latex,
                "repaired_latex": repaired,
                "transforms": transforms,
                "block": block,
            }
        )

    katex_version, validation = _validate(validation_inputs, node_executable)
    selected: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for candidate in candidates:
        block_id = str(candidate["block_id"])
        original = validation[f"{block_id}:original"]
        repaired = validation[f"{block_id}:repaired"]
        audit = {
            key: value for key, value in candidate.items() if key != "block"
        }
        audit.update(
            {
                "original_renderable": bool(original["valid"]),
                "original_render_error": original.get("error"),
                "repaired_renderable": bool(repaired["valid"]),
                "gold_used": False,
            }
        )
        if original["valid"] or not repaired["valid"]:
            rejected.append(audit)
            continue
        block = candidate["block"]
        source = str(block.get("latex_source") or block.get("latex") or "")
        block["latex_source"] = source
        block["latex"] = str(candidate["repaired_latex"])
        block["markdown"] = f"\\[\n{block['latex']}\n\\]"
        prior_repairs = block.get("formula_repairs")
        repairs = list(prior_repairs) if isinstance(prior_repairs, list) else []
        repairs.extend(str(item) for item in candidate["transforms"])
        block["formula_repairs"] = repairs
        provenance = block.get("provenance")
        if isinstance(provenance, dict):
            provenance["formula_normalization"] = (
                "strict-katex-invalid-to-valid-environment-repair"
            )
        natural_language = block.get("natural_language")
        if isinstance(natural_language, dict):
            natural_language["requires_review"] = True
        selected.append(audit)

    inline_selected: list[dict[str, Any]] = []
    inline_rejected: list[dict[str, Any]] = []
    by_block: dict[str, list[dict[str, Any]]] = {}
    for candidate in inline_candidates:
        by_block.setdefault(str(candidate["block_id"]), []).append(candidate)
    for block_candidates in by_block.values():
        block = block_candidates[0]["block"]
        markdown = str(block.get("markdown") or "")
        selected_transforms: list[str] = []
        for candidate in reversed(block_candidates):
            rendered = validation[str(candidate["id"])]
            audit = {
                key: value
                for key, value in candidate.items()
                if key not in {"block", "start", "end"}
            }
            audit.update(
                {
                    "payload_renderable": bool(rendered["valid"]),
                    "payload_render_error": rendered.get("error"),
                    "gold_used": False,
                }
            )
            if not rendered["valid"]:
                inline_rejected.append(audit)
                continue
            markdown = (
                markdown[: int(candidate["start"])]
                + str(candidate["replacement"])
                + markdown[int(candidate["end"]) :]
            )
            selected_transforms.append(str(candidate["transform"]))
            inline_selected.append(audit)
        if markdown == block.get("markdown"):
            continue
        block["markdown_source"] = str(block.get("markdown") or "")
        block["markdown"] = markdown
        block["inline_formulas"] = _inline_formulas(markdown)
        prior_repairs = block.get("delimiter_repairs")
        repairs = list(prior_repairs) if isinstance(prior_repairs, list) else []
        repairs.extend(reversed(selected_transforms))
        block["delimiter_repairs"] = repairs
        text, complete = _naturalize_inline_math(markdown)
        natural_language = block.get("natural_language")
        if isinstance(natural_language, dict):
            natural_language.update(
                {
                    "text": text,
                    "complete": complete,
                    "requires_review": True,
                }
            )
        provenance = block.get("provenance")
        if isinstance(provenance, dict):
            provenance["formula_delimiter_normalization"] = (
                "inline-delimiter-character-order-preserving"
            )
    inline_selected.reverse()
    inline_rejected.reverse()

    experiment_run_id = f"{document['run_id']}-formula-env-repair"
    document["run_id"] = experiment_run_id
    document["created_at"] = datetime.now(UTC).isoformat()
    recognition = document.get("recognition")
    if isinstance(recognition, dict):
        recognition["mode"] = (
            str(recognition.get("mode") or "")
            + "+strict-katex-environment-repair"
        )
    document["formula_syntax_repair"] = {
        "gold_used": False,
        "katex_version": katex_version,
        "selection_rule": (
            "Apply only when a deterministic environment-pairing candidate "
            "changes an original formula that fails pinned strict KaTeX into "
            "a formula that passes it. Preserve the recognizer source and "
            "keep the block marked for review."
        ),
        "selected_count": len(selected),
        "rejected_count": len(rejected),
        "selected": selected,
        "rejected": rejected,
        "inline_delimiter_selected_count": len(inline_selected),
        "inline_delimiter_rejected_count": len(inline_rejected),
        "inline_delimiter_selected": inline_selected,
        "inline_delimiter_rejected": inline_rejected,
    }
    validate_document(document)

    shutil.copytree(source_run, output_run)
    _write_object(output_run / "document.json", document)
    run_manifest["run_id"] = experiment_run_id
    run_manifest["mode"] = document["recognition"]["mode"]
    _write_object(output_run / "run.json", run_manifest)
    render_document_outputs(document, output_run, output_run / "raw")
    source_pdf = Path(str(run_manifest["source"])).resolve()
    validation_report = validate_run(output_run, source_pdf)

    result = {
        "schema_version": "1.0",
        "source_run": str(source_run),
        "output_run": str(output_run),
        "run_id": experiment_run_id,
        "gold_used": False,
        "katex_version": katex_version,
        "selected_count": len(selected),
        "rejected_count": len(rejected),
        "selected": selected,
        "rejected": rejected,
        "inline_delimiter_selected_count": len(inline_selected),
        "inline_delimiter_rejected_count": len(inline_rejected),
        "inline_delimiter_selected": inline_selected,
        "inline_delimiter_rejected": inline_rejected,
        "validation_summary": validation_report["summary"],
        "validation_metrics": {
            key: validation_report["metrics"].get(key)
            for key in (
                "formula_count",
                "formula_structural_failures",
                "katex_pass_rate",
                "katex_failures",
                "formula_repair_count",
            )
        },
    }
    _write_object(output_run / "formula-repair-experiment.json", result)
    return result


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("source_run", type=Path)
    parser.add_argument("output_run", type=Path)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    result = run(
        args.source_run,
        args.output_run,
        node_executable=args.node,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
