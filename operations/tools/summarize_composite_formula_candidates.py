from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import formula_renderability_risks


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def unwrap_formula(value: str) -> str:
    text = value.strip()
    if text.startswith(r"\[") and text.endswith(r"\]"):
        return text[2:-2].strip()
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidates", required=True, type=Path, action="append")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    candidate_results: dict[str, dict[str, Any]] = {}
    candidate_reports: list[str] = []
    for candidate_path in args.candidates:
        resolved = candidate_path.resolve()
        candidate_reports.append(str(resolved))
        candidate_report = read_json(resolved)
        for result in candidate_report.get("results", []):
            if isinstance(result, dict):
                candidate_results[str(result.get("job_id") or "")] = result
    plan = read_json(args.plan.resolve())
    jobs = {
        str(job.get("job_id") or ""): job
        for job in plan.get("region_jobs", [])
        if isinstance(job, dict) and job.get("role") == "residual-formula"
    }
    comparisons: list[dict[str, Any]] = []
    for result in candidate_results.values():
        if not isinstance(result, dict):
            continue
        job_id = str(result.get("job_id") or "")
        job = jobs.get(job_id, {})
        formula_candidates = job.get("formula_candidates", [])
        source = formula_candidates[0] if formula_candidates else {}
        tasks = result.get("tasks", [])
        task = tasks[0] if tasks and isinstance(tasks[0], dict) else {}
        source_latex = str(source.get("latex") or "")
        candidate_latex = unwrap_formula(str(task.get("content") or ""))
        source_risks = formula_renderability_risks(source_latex)
        candidate_risks = formula_renderability_risks(candidate_latex)
        review_flags: list[str] = []
        if not candidate_latex:
            review_flags.append("empty-candidate")
        if source.get("kind") in {"inline", "table-cell"} and len(candidate_latex) > max(
            80, len(source_latex) * 4
        ):
            review_flags.append("overscoped-region-transcription")
        source_has_blank = bool(re.search(r"_{3,}|\\phantom", source_latex))
        candidate_fills_blank = bool(
            re.search(r"\\underline\s*\{\s*\\text\s*\{(?!\s*_)", candidate_latex)
            or (
                source_has_blank
                and not re.search(r"_{3,}|\\phantom", candidate_latex)
                and bool(re.search(r"[A-Za-z]{4,}", candidate_latex))
            )
        )
        if source_has_blank and candidate_fills_blank:
            review_flags.append("blank-answer-inference")
        if (
            source.get("kind") == "inline"
            and source_latex.lstrip().startswith(("(", "[", "\\left"))
            and bool(re.match(r"[A-Za-z]", candidate_latex.lstrip()))
        ):
            review_flags.append("inline-boundary-context-leak")
        if candidate_risks:
            review_flags.append("candidate-structure-risk")
        comparisons.append(
            {
                "job_id": job_id,
                "block_id": result.get("block_id"),
                "page": result.get("page"),
                "kind": source.get("kind"),
                "source_latex": source_latex,
                "source_structural_risks": source_risks,
                "candidate_latex": candidate_latex,
                "candidate_structural_risks": candidate_risks,
                "candidate_structure_gate_passed": bool(candidate_latex)
                and not candidate_risks,
                "review_flags": review_flags,
                "automatic_selection": False,
                "selection_reason": "semantic-equivalence-requires-gold-or-human-review",
            }
        )

    report = {
        "schema_version": "falconest-formula-candidate-comparison-1.0",
        "status": "DIAGNOSTIC_CANDIDATES_REQUIRE_ADJUDICATION",
        "gold_used": False,
        "holdout": False,
        "score_eligible": False,
        "automatic_replacement_performed": False,
        "candidate_reports_in_precedence_order": candidate_reports,
        "summary": {
            "formula_jobs": len(comparisons),
            "candidate_tasks_completed": sum(
                bool(item["candidate_latex"]) for item in comparisons
            ),
            "source_structure_risky": sum(
                bool(item["source_structural_risks"]) for item in comparisons
            ),
            "candidate_structure_gate_passed": sum(
                item["candidate_structure_gate_passed"] for item in comparisons
            ),
            "candidate_structure_gate_failed": sum(
                not item["candidate_structure_gate_passed"] for item in comparisons
            ),
            "overscoped_candidates": sum(
                "overscoped-region-transcription" in item["review_flags"]
                for item in comparisons
            ),
            "blank_answer_inferences": sum(
                "blank-answer-inference" in item["review_flags"]
                for item in comparisons
            ),
            "inline_boundary_context_leaks": sum(
                "inline-boundary-context-leak" in item["review_flags"]
                for item in comparisons
            ),
            "automatic_selected": 0,
            "requires_semantic_adjudication": len(comparisons),
        },
        "comparisons": comparisons,
        "claim_boundary": (
            "A balanced candidate is only syntactically plausible. Without Gold or independent "
            "human adjudication it cannot be called correct or automatically replace the source."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
