from __future__ import annotations

import argparse
import json
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import formula_renderability_risks


PROJECT_ROOT = Path(__file__).resolve().parents[2]
KATEX_VALIDATOR = PROJECT_ROOT / "scripts" / "katex_validate.js"


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"Expected JSON object: {path}")
    return value


def canonical_tokens(latex: str) -> list[str]:
    value = latex.strip()
    value = re.sub(
        r"\\(?:left|right|displaystyle|textstyle|scriptstyle|scriptscriptstyle)\b",
        "",
        value,
    )
    value = re.sub(
        r"\\(?:mathrm|mathbf|mathsf|mathfrak|mathcal)\s*\{([^{}]*)\}",
        r"\1",
        value,
    )
    return [
        token.casefold()
        for token in re.findall(r"\\[A-Za-z]+|[A-Za-z]+|\d+(?:\.\d+)?|[^\s{}]", value)
    ]


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, canonical_tokens(left), canonical_tokens(right)).ratio()


def strict_katex(values: dict[str, str], node: str) -> tuple[str, dict[str, Any]]:
    completed = subprocess.run(
        [node, str(KATEX_VALIDATOR)],
        input=json.dumps(
            [{"id": key, "latex": value} for key, value in values.items()],
            ensure_ascii=False,
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        check=False,
        timeout=120,
    )
    if completed.returncode:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
    payload = json.loads(completed.stdout)
    return str(payload.get("katex_version") or ""), {
        str(item.get("id") or ""): item for item in payload.get("results", [])
    }


def summarize(
    resource_path: Path,
    validation_path: Path,
    audit_path: Path,
    candidates_path: Path,
    *,
    node: str,
) -> dict[str, Any]:
    resource = read_object(resource_path)
    validation = read_object(validation_path)
    audit = read_object(audit_path)
    candidates = read_object(candidates_path)

    audit_items = {
        str(item.get("id") or ""): item
        for item in audit.get("items", [])
        if isinstance(item, dict)
    }
    rows: list[dict[str, Any]] = []
    katex_inputs: dict[str, str] = {}
    for record in candidates.get("records", []):
        if not isinstance(record, dict):
            continue
        formula_id = str(record.get("formula_id") or "")
        primary = str(record.get("primary_candidate") or "")
        candidate = str(record.get("mfr_candidate") or "")
        katex_inputs[f"{formula_id}:primary"] = primary
        katex_inputs[f"{formula_id}:candidate"] = candidate
        rows.append(
            {
                "formula_id": formula_id,
                "block_id": record.get("block_id"),
                "page": record.get("page"),
                "crop": record.get("crop"),
                "primary_latex": primary,
                "candidate_latex": candidate,
                "primary_structural_risks": formula_renderability_risks(primary),
                "candidate_structural_risks": formula_renderability_risks(candidate),
                "primary_candidate_similarity": similarity(primary, candidate),
                "object_text_has_undecodable_glyph": "UNDECODABLE_GLYPH"
                in str(audit_items.get(formula_id, {}).get("object_text") or ""),
                "automatic_selection": False,
                "requires_human_or_independent_semantic_adjudication": True,
            }
        )

    katex_version, katex = strict_katex(katex_inputs, node)
    for row in rows:
        formula_id = row["formula_id"]
        primary_result = katex.get(f"{formula_id}:primary", {})
        candidate_result = katex.get(f"{formula_id}:candidate", {})
        row["primary_strict_katex_valid"] = bool(primary_result.get("valid"))
        row["primary_strict_katex_error"] = primary_result.get("error")
        row["candidate_strict_katex_valid"] = bool(candidate_result.get("valid"))
        row["candidate_strict_katex_error"] = candidate_result.get("error")
        row["syntactic_repair_signal"] = bool(
            not primary_result.get("valid") and candidate_result.get("valid")
        )

    baseline_seconds = float(resource.get("runtime", {}).get("wall_seconds") or 0)
    inference_seconds = float(candidates.get("elapsed_seconds") or 0)
    model_load_seconds = float(
        candidates.get("runtime", {}).get("model_load_seconds") or 0
    )
    specialist_seconds = inference_seconds + model_load_seconds
    combined_seconds = baseline_seconds + specialist_seconds
    hard_budget = float(resource.get("runtime", {}).get("timeout_seconds") or 1800)
    metrics = validation.get("metrics", {})
    return {
        "schema_version": "falconest-resilient-v16-formula-residual-summary-1.0",
        "status": "COMPLETED_NEEDS_REVIEW_NOT_PROMOTED",
        "gold_used": False,
        "holdout_used": False,
        "score_eligible": False,
        "automatic_replacement_performed": False,
        "inputs": {
            "resource_profile": str(resource_path.resolve()),
            "validation_report": str(validation_path.resolve()),
            "region_audit": str(audit_path.resolve()),
            "candidate_report": str(candidates_path.resolve()),
        },
        "policy": {
            "syntax_is_not_semantics": True,
            "automatic_selection_requires": (
                "independent semantic agreement or adjudication; KaTeX renderability alone "
                "is insufficient"
            ),
            "automatic_selected": 0,
        },
        "katex_version": katex_version,
        "summary": {
            "pages": int(metrics.get("represented_page_count") or 0),
            "baseline_formula_count": int(metrics.get("formula_count") or 0),
            "baseline_formula_structural_failures": int(
                metrics.get("formula_structural_failures") or 0
            ),
            "baseline_katex_failures": int(metrics.get("katex_failures") or 0),
            "unique_residual_failures": int(audit.get("failure_count") or 0),
            "mapped_crops": int(audit.get("mapped_count") or 0),
            "unmapped_failures": int(audit.get("failure_count") or 0)
            - int(audit.get("mapped_count") or 0),
            "candidate_outputs": len(rows),
            "candidate_structure_passed": sum(
                not row["candidate_structural_risks"] for row in rows
            ),
            "candidate_strict_katex_valid": sum(
                row["candidate_strict_katex_valid"] for row in rows
            ),
            "syntactic_repair_signals": sum(row["syntactic_repair_signal"] for row in rows),
            "candidate_similarity_ge_0_90": sum(
                row["primary_candidate_similarity"] >= 0.90 for row in rows
            ),
            "candidate_similarity_ge_0_75": sum(
                row["primary_candidate_similarity"] >= 0.75 for row in rows
            ),
            "object_text_with_undecodable_glyph": sum(
                row["object_text_has_undecodable_glyph"] for row in rows
            ),
            "automatic_selected": 0,
            "baseline_wall_seconds": baseline_seconds,
            "specialist_model_load_seconds": model_load_seconds,
            "specialist_inference_seconds": inference_seconds,
            "combined_observed_stage_seconds": combined_seconds,
            "hard_budget_seconds": hard_budget,
            "within_budget_by_observed_stage_sum": combined_seconds < hard_budget,
            "budget_margin_seconds": hard_budget - combined_seconds,
        },
        "items": rows,
        "claim_boundary": (
            "The baseline and specialist were observed as consecutive measured stages, not as "
            "one integrated replacement-producing rerun. Candidate syntax/renderability is a "
            "triage signal only. No Gold, holdout, or automatic replacement was used."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resource", required=True, type=Path)
    parser.add_argument("--validation", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    report = summarize(
        args.resource.resolve(),
        args.validation.resolve(),
        args.audit.resolve(),
        args.candidates.resolve(),
        node=args.node,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
