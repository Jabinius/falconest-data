from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import (
    formula_renderability_risks,
    repair_formula_syntax,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
KATEX_VALIDATOR = PROJECT_ROOT / "scripts" / "katex_validate.js"


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def build_candidates(plan: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for job in plan.get("region_jobs", []):
        if not isinstance(job, dict) or job.get("role") != "residual-formula":
            continue
        for index, source in enumerate(job.get("formula_candidates", [])):
            if not isinstance(source, dict):
                continue
            latex = str(source.get("latex") or "")
            repaired, transforms = repair_formula_syntax(latex)
            if not transforms or repaired == latex:
                continue
            candidates.append(
                {
                    "id": f"{job.get('job_id')}-deterministic-{index}",
                    "job_id": job.get("job_id"),
                    "block_id": job.get("block_id"),
                    "page": job.get("page"),
                    "kind": source.get("kind"),
                    "source_latex": latex,
                    "candidate_latex": repaired,
                    "transforms": transforms,
                    "source_structural_risks": formula_renderability_risks(latex),
                    "candidate_structural_risks": formula_renderability_risks(repaired),
                    "semantic_content_added": False,
                    "automatic_selection": False,
                }
            )
    return candidates


def validate_katex(candidates: list[dict[str, Any]], node: str) -> tuple[str, dict[str, Any]]:
    payload = [
        {"id": item["id"], "latex": item["candidate_latex"]}
        for item in candidates
    ]
    completed = subprocess.run(
        [node, str(KATEX_VALIDATOR)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    value = json.loads(completed.stdout)
    return str(value.get("katex_version") or ""), {
        str(item.get("id") or ""): item for item in value.get("results", [])
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()

    plan = read_json(args.plan.resolve())
    candidates = build_candidates(plan)
    katex_version, validation = validate_katex(candidates, args.node)
    for item in candidates:
        result = validation.get(str(item["id"]), {})
        item["strict_katex_valid"] = bool(result.get("valid"))
        item["strict_katex_error"] = result.get("error")

    report = {
        "schema_version": "falconest-deterministic-formula-repair-candidates-1.0",
        "status": "CANDIDATES_NOT_APPLIED",
        "created_at": datetime.now(UTC).isoformat(),
        "gold_used": False,
        "holdout": False,
        "score_eligible": False,
        "katex_version": katex_version,
        "summary": {
            "formula_jobs": sum(
                isinstance(job, dict) and job.get("role") == "residual-formula"
                for job in plan.get("region_jobs", [])
            ),
            "deterministic_candidates": len(candidates),
            "strict_katex_valid": sum(item["strict_katex_valid"] for item in candidates),
            "strict_katex_invalid": sum(not item["strict_katex_valid"] for item in candidates),
            "semantic_content_added": sum(
                item["semantic_content_added"] for item in candidates
            ),
            "automatic_selected": 0,
        },
        "candidates": candidates,
        "claim_boundary": (
            "Candidates use a fixed syntax-only transform and add no semantic content. "
            "Strict KaTeX validity proves renderability only; candidates remain unapplied "
            "until export-level visual and human review confirms equivalence."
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
