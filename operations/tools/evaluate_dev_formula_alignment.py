from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from pipeline.util import sha256_file
from pipeline.validation.gold import _normalize_latex


ROOT = Path(__file__).resolve().parents[2]


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def _public_annotation(annotation_path: Path, source_id: str) -> dict[str, Any]:
    value = json.loads(annotation_path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise TypeError("OmniDocBench annotation must be a list")
    for item in value:
        if isinstance(item, dict) and source_id in json.dumps(item, ensure_ascii=False):
            return item
    raise KeyError(f"Source id not found in annotation: {source_id}")


def _reference_formulas(annotation: dict[str, Any]) -> list[str]:
    return [
        str(item.get("latex") or "")
        for item in annotation.get("layout_dets", [])
        if isinstance(item, dict)
        and item.get("category_type") == "equation_isolated"
        and str(item.get("latex") or "").strip()
    ]


def _expand_array(value: str) -> list[str]:
    text = str(value or "").strip()
    text = re.sub(r"\\begin\{array\}\{[^{}]*\}", "", text)
    text = re.sub(r"\\end\{array\}", "", text)
    return [piece.strip() for piece in re.split(r"\\\\", text) if piece.strip()]


def _normalize(value: str) -> str:
    # Public annotations use $$ delimiters while the normalized document stores
    # the inner LaTeX. Delimiters are presentation syntax, not formula content.
    return _normalize_latex(str(value or "").replace("$$", ""))


def _ordered_exact(reference: list[str], actual: list[str]) -> int:
    return sum(left == right for left, right in zip(reference, actual))


def _coverage(reference: list[str], actual: list[str]) -> int:
    remaining = list(actual)
    matched = 0
    for item in reference:
        try:
            index = remaining.index(item)
        except ValueError:
            continue
        matched += 1
        remaining.pop(index)
    return matched


def evaluate(
    *, document_path: Path, annotation_path: Path, source_id: str, composite_page: int
) -> dict[str, Any]:
    document = _read_object(document_path)
    annotation = _public_annotation(annotation_path, source_id)
    reference_raw = _reference_formulas(annotation)
    candidate_blocks = [
        str(item.get("latex") or "")
        for item in document.get("blocks", [])
        if isinstance(item, dict)
        and item.get("type") == "formula"
        and int(item.get("page") or 0) == composite_page
        and str(item.get("latex") or "").strip()
    ]
    expanded_raw = [part for item in candidate_blocks for part in _expand_array(item)]
    reference = [_normalize(item) for item in reference_raw]
    candidates = [_normalize(item) for item in candidate_blocks]
    expanded = [_normalize(item) for item in expanded_raw]
    expanded_matched = _coverage(reference, expanded)
    result = {
        "schema_version": "falconest-dev-formula-alignment-v1",
        "status": "COMPLETED_NON_SCORING_DEVELOPMENT_DIAGNOSTIC",
        "source_id": source_id,
        "composite_page": composite_page,
        "document": str(document_path.resolve()),
        "document_sha256": sha256_file(document_path),
        "annotation": str(annotation_path.resolve()),
        "annotation_sha256": sha256_file(annotation_path),
        "reference": {
            "kind": "OmniDocBench public development annotation",
            "formulas": len(reference),
            "raw_latex": reference_raw,
        },
        "candidate": {
            "formula_blocks": len(candidates),
            "expanded_formula_lines": len(expanded),
            "raw_latex": candidate_blocks,
        },
        "metrics": {
            "block_order_exact": _ordered_exact(reference, candidates),
            "block_order_exact_rate": (
                _ordered_exact(reference, candidates) / max(len(reference), len(candidates), 1)
            ),
            "expanded_order_exact": _ordered_exact(reference, expanded),
            "expanded_reference_coverage": expanded_matched / max(len(reference), 1),
            "expanded_reference_matched": expanded_matched,
            "reference_count_error": len(expanded) - len(reference),
        },
        "reference_used_at_evaluation": True,
        "gold_used_at_inference": False,
        "holdout": False,
        "score_eligible": False,
        "claim_boundary": (
            "This compares one development page with its public annotation to diagnose "
            "formula segmentation and recall. It is not Human Gold, not holdout, and "
            "does not establish mathematical correctness or a deployable score."
        ),
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--document", required=True, type=Path)
    parser.add_argument("--annotation", required=True, type=Path)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--composite-page", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(
        document_path=args.document.resolve(),
        annotation_path=args.annotation.resolve(),
        source_id=args.source_id,
        composite_page=args.composite_page,
    )
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite: {args.output}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "metrics": result["metrics"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
