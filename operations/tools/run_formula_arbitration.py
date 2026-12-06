from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import document_markdown
from pipeline.protocol import validate_document


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


DISPLAY_FORMULA = re.compile(r"\$\$(.*?)\$\$|\\\[(.*?)\\\]", re.DOTALL)


def _formula_signature(value: str) -> str:
    result = re.sub(
        r"\\(?:begin|end)\{(?:aligned|alignedat|array|gathered|matrix)\}"
        r"(?:\{[^{}]*\})?",
        "",
        value,
    )
    result = result.replace(r"\\", "").replace("&", "")
    return re.sub(r"\s+", "", result)


def _locate_primary_formula(
    markdown: str,
    *,
    latex_source: str,
    latex: str,
) -> dict[str, Any]:
    exact_count = markdown.count(latex_source)
    if exact_count == 1:
        start = markdown.index(latex_source)
        return {
            "start": start,
            "end": start + len(latex_source),
            "source": latex_source,
            "method": "exact-latex-source",
            "similarity": 1.0,
        }
    target = _formula_signature(latex)
    matches = list(DISPLAY_FORMULA.finditer(markdown))
    candidates: list[dict[str, Any]] = []
    for start_index in range(len(matches)):
        for end_index in range(
            start_index, min(len(matches), start_index + 8)
        ):
            fragments = [
                match.group(1)
                if match.group(1) is not None
                else match.group(2) or ""
                for match in matches[start_index : end_index + 1]
            ]
            signature = _formula_signature(" ".join(fragments))
            if not signature:
                continue
            similarity = SequenceMatcher(None, target, signature).ratio()
            candidates.append(
                {
                    "start": matches[start_index].start(),
                    "end": matches[end_index].end(),
                    "source": markdown[
                        matches[start_index].start() : matches[end_index].end()
                    ],
                    "method": "contiguous-display-formula-signature",
                    "similarity": similarity,
                    "fragment_count": end_index - start_index + 1,
                }
            )
    candidates.sort(
        key=lambda item: (
            float(item["similarity"]),
            -abs(len(_formula_signature(str(item["source"]))) - len(target)),
        ),
        reverse=True,
    )
    if not candidates or float(candidates[0]["similarity"]) < 0.8:
        raise ValueError("Primary formula could not be aligned to lossless Markdown")
    if (
        len(candidates) > 1
        and float(candidates[0]["similarity"])
        == float(candidates[1]["similarity"])
    ):
        raise ValueError("Primary formula alignment is ambiguous")
    return candidates[0]


def _selectable_pairs(report: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for pair in report.get("pairs", []):
        if (
            isinstance(pair, dict)
            and pair.get("renderability_decision") == "select-auxiliary"
        ):
            grouped.setdefault(str(pair["document_id"]), []).append(pair)
    return grouped


def run(
    dataset_root: Path,
    fusion_root: Path,
    renderability_report_path: Path,
    output_root: Path,
) -> dict[str, Any]:
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite experiment: {output_root}")
    outputs_root = output_root / "outputs"
    documents_root = output_root / "documents"
    outputs_root.mkdir(parents=True)
    documents_root.mkdir(parents=True)

    fusion_experiment = _read_json(fusion_root / "experiment.json")
    renderability_report = _read_json(renderability_report_path)
    report_sha256 = hashlib.sha256(
        renderability_report_path.read_bytes()
    ).hexdigest()
    pairs_by_document = _selectable_pairs(renderability_report)
    records: list[dict[str, Any]] = []

    for source_record in fusion_experiment.get("records", []):
        if (
            not isinstance(source_record, dict)
            or source_record.get("status") != "COMPLETED"
        ):
            continue
        document_id = str(source_record["id"])
        source = Path(str(source_record["source"])).resolve()
        document_path = (
            fusion_root / "documents" / document_id / "document.json"
        )
        record: dict[str, Any] = {
            "id": document_id,
            "category": source_record.get("category"),
            "source": str(source),
            "status": "FAILED",
            "error": None,
            "selection_count": 0,
        }
        try:
            document = copy.deepcopy(_read_json(document_path))
            validate_document(document)
            rendering = document.get("rendering")
            if not isinstance(rendering, dict) or not isinstance(
                rendering.get("primary_markdown"), str
            ):
                raise ValueError("Lossless primary Markdown is missing")
            markdown = str(rendering["primary_markdown"])
            decisions: list[dict[str, Any]] = []
            blocks = {
                str(block.get("id")): block
                for block in document["blocks"]
                if isinstance(block, dict)
            }

            for pair in pairs_by_document.get(document_id, []):
                block = blocks.get(str(pair["primary_block_id"]))
                if block is None or block.get("type") != "formula":
                    raise KeyError(f"Formula block not found: {pair['pair_id']}")
                alternatives = block.get("candidate_alternatives")
                if not isinstance(alternatives, list):
                    raise ValueError("Formula alternatives are missing")
                auxiliary = next(
                    (
                        item
                        for item in alternatives
                        if isinstance(item, dict)
                        and str(item.get("block_id"))
                        == str(pair["auxiliary_block_id"])
                    ),
                    None,
                )
                if auxiliary is None:
                    raise KeyError(
                        f"Auxiliary block not found: {pair['pair_id']}"
                    )
                original_latex = str(block["latex"])
                auxiliary_latex = str(auxiliary["value"])
                if (
                    original_latex != pair["primary_latex"]
                    or auxiliary_latex != pair["auxiliary_latex"]
                ):
                    raise ValueError(
                        f"Renderability report drift: {pair['pair_id']}"
                    )
                original_source = str(
                    block.get("latex_source")
                    or f"$${original_latex}$$"
                )
                alignment = _locate_primary_formula(
                    markdown,
                    latex_source=original_source,
                    latex=original_latex,
                )
                replacement = f"$${auxiliary_latex}$$"
                markdown = (
                    markdown[: int(alignment["start"])]
                    + replacement
                    + markdown[int(alignment["end"]) :]
                )

                original_candidate = {
                    "source": copy.deepcopy(block.get("provenance")),
                    "block_id": block.get("id"),
                    "type": "formula",
                    "value": original_latex,
                    "selected": False,
                    "selection_reason": (
                        "strict-katex-primary-invalid-auxiliary-valid"
                    ),
                }
                auxiliary["selected"] = True
                auxiliary["selection_reason"] = (
                    "strict-katex-primary-invalid-auxiliary-valid"
                )
                alternatives.append(original_candidate)
                block["latex"] = auxiliary_latex
                block["latex_source"] = replacement
                block["markdown"] = f"\\[\n{auxiliary_latex}\n\\]"
                block["requires_review"] = True
                block.setdefault("field_provenance", {})["latex"] = {
                    "method": "strict-local-katex-renderability-arbitration",
                    "source_block_id": pair["auxiliary_block_id"],
                    "renderability_report_sha256": report_sha256,
                    "primary_renderable": False,
                    "auxiliary_renderable": True,
                    "requires_review": True,
                }
                narration = block.get("natural_language")
                if isinstance(narration, dict):
                    narration["text"] = f"公式（LaTeX）：{auxiliary_latex}"
                    narration["requires_review"] = True
                decisions.append(
                    {
                        "pair_id": pair["pair_id"],
                        "primary_block_id": pair["primary_block_id"],
                        "auxiliary_block_id": pair["auxiliary_block_id"],
                        "original_latex": original_latex,
                        "selected_latex": auxiliary_latex,
                        "markdown_alignment": {
                            key: value
                            for key, value in alignment.items()
                            if key not in {"source"}
                        },
                        "rule": (
                            "primary strict KaTeX failure and auxiliary success"
                        ),
                    }
                )

            rendering.update(
                {
                    "primary_markdown": markdown,
                    "primary_markdown_sha256": _sha256_text(markdown),
                    "formula_arbitration_applied": bool(decisions),
                    "formula_arbitration_report": str(
                        renderability_report_path.resolve()
                    ),
                    "formula_arbitration_report_sha256": report_sha256,
                }
            )
            document["run_id"] = f"formula-arbitration-{document_id}"
            document["created_at"] = datetime.now(UTC).isoformat()
            document["recognition"]["mode"] = (
                "infinity-primary-mineru-katex-arbitration"
            )
            document["formula_arbitration"] = {
                "gold_used": False,
                "selection_count": len(decisions),
                "decisions": decisions,
            }
            validate_document(document)

            relative_pdf = source.relative_to(dataset_root)
            output_path = outputs_root / relative_pdf.with_suffix(".md")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                document_markdown(document, document_path.parent),
                encoding="utf-8",
                newline="\n",
            )
            destination_document = (
                documents_root / document_id / "document.json"
            )
            _write_json(destination_document, document)
            record.update(
                {
                    "status": "COMPLETED",
                    "output": str(output_path),
                    "document": str(destination_document),
                    "selection_count": len(decisions),
                    "decisions": decisions,
                }
            )
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        records.append(record)

    completed = [record for record in records if record["status"] == "COMPLETED"]
    result = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if records and len(completed) == len(records)
            else "PARTIAL_FAILURE"
        ),
        "framework": "falconest-fusion",
        "version": "1.1-experimental",
        "mode": "infinity-primary-mineru-katex-arbitration",
        "policy": {
            "gold_used_for_decisions": False,
            "rule": (
                "select spatially aligned auxiliary formula only when pinned "
                "strict KaTeX rejects the primary and accepts the auxiliary"
            ),
            "renderability_report": str(renderability_report_path.resolve()),
            "renderability_report_sha256": report_sha256,
        },
        "inputs": {
            "fusion_experiment": str((fusion_root / "experiment.json").resolve()),
        },
        "expected_documents": len(records),
        "completed_documents": len(completed),
        "failed_documents": len(records) - len(completed),
        "selected_formula_count": sum(
            int(record["selection_count"]) for record in completed
        ),
        "records": records,
    }
    _write_json(output_root / "experiment.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply a Gold-free strict KaTeX formula arbitration policy."
    )
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("fusion_root", type=Path)
    parser.add_argument("renderability_report", type=Path)
    parser.add_argument("output_root", type=Path)
    args = parser.parse_args()

    result = run(
        args.dataset_root.resolve(),
        args.fusion_root.resolve(),
        args.renderability_report.resolve(),
        args.output_root.resolve(),
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "completed_documents": result["completed_documents"],
                "selected_formula_count": result["selected_formula_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if result["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
