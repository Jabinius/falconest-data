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
EXPERTS = ("paddleocr_vl_1_6", "unimernet_small", "pp_formulanet_plus_m")


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def canonical_tokens(latex: str) -> list[str]:
    value = latex.strip()
    if value.startswith(r"\[") and value.endswith(r"\]"):
        value = value[2:-2]
    value = re.sub(
        r"\\(?:left|right|displaystyle|textstyle|scriptstyle|scriptscriptstyle)\b",
        "",
        value,
    )
    value = re.sub(r"\\(?:mathrm|mathbf|mathsf|mathfrak|mathcal)\s*\{([^{}]*)\}", r"\1", value)
    return [
        token.casefold()
        for token in re.findall(r"\\[A-Za-z]+|[A-Za-z]+|\d+(?:\.\d+)?|[^\s{}]", value)
    ]


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, canonical_tokens(left), canonical_tokens(right)).ratio()


def strict_katex(candidates: dict[str, str], node: str) -> tuple[str, dict[str, Any]]:
    payload = [{"id": key, "latex": value} for key, value in candidates.items()]
    completed = subprocess.run(
        [node, str(KATEX_VALIDATOR)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    result = json.loads(completed.stdout)
    return str(result.get("katex_version") or ""), {
        str(item.get("id") or ""): item for item in result.get("results", [])
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--paddle-comparison", required=True, type=Path)
    parser.add_argument("--paddle-runtime", required=True, type=Path, action="append")
    parser.add_argument("--unimernet", required=True, type=Path)
    parser.add_argument("--pp-formulanet", required=True, type=Path)
    parser.add_argument("--deterministic", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--node", default="node")
    parser.add_argument("--near-consensus", type=float, default=0.90)
    args = parser.parse_args()

    plan = read_object(args.plan.resolve())
    paddle = read_object(args.paddle_comparison.resolve())
    paddle_runtimes = [read_object(path.resolve()) for path in args.paddle_runtime]
    unimernet = read_object(args.unimernet.resolve())
    pp_formulanet = read_object(args.pp_formulanet.resolve())
    deterministic = read_object(args.deterministic.resolve())

    source_jobs = {
        str(job.get("block_id") or ""): job
        for job in plan.get("region_jobs", [])
        if isinstance(job, dict)
        and job.get("role") == "residual-formula"
        and job.get("formula_candidates")
    }
    paddle_values = {
        str(item.get("block_id") or ""): str(item.get("candidate_latex") or "")
        for item in paddle.get("comparisons", [])
        if isinstance(item, dict)
    }
    unimernet_values = {
        str(item.get("block_id") or ""): str(item.get("mfr_candidate") or "")
        for item in unimernet.get("records", [])
        if isinstance(item, dict)
    }
    pp_values = {
        str(item.get("block_id") or ""): str(item.get("mfr_candidate") or "")
        for item in pp_formulanet.get("records", [])
        if isinstance(item, dict)
    }
    deterministic_values = {
        str(item.get("block_id") or ""): item
        for item in deterministic.get("candidates", [])
        if isinstance(item, dict)
    }

    all_candidates: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for block_id, job in source_jobs.items():
        job_id = str(job.get("job_id") or "")
        source = job.get("formula_candidates", [{}])[0]
        values = {
            "paddleocr_vl_1_6": paddle_values.get(block_id, ""),
            "unimernet_small": unimernet_values.get(block_id, ""),
            "pp_formulanet_plus_m": pp_values.get(block_id, ""),
        }
        for expert, value in values.items():
            all_candidates[f"{job_id}:{expert}"] = value
        source_latex = str(source.get("latex") or "")
        pairwise: list[dict[str, Any]] = []
        for left_index, left in enumerate(EXPERTS):
            for right in EXPERTS[left_index + 1 :]:
                score = similarity(values[left], values[right])
                pairwise.append(
                    {
                        "left": left,
                        "right": right,
                        "similarity": score,
                        "near_consensus": score >= args.near_consensus,
                    }
                )
        rows.append(
            {
                "job_id": job_id,
                "block_id": block_id,
                "page": job.get("page"),
                "kind": source.get("kind"),
                "source_latex": source_latex,
                "source_structural_risks": formula_renderability_risks(source_latex),
                "experts": {
                    expert: {
                        "candidate_latex": value,
                        "structural_risks": formula_renderability_risks(value),
                        "source_similarity": similarity(source_latex, value),
                    }
                    for expert, value in values.items()
                },
                "pairwise": pairwise,
                "near_consensus_pairs": sum(item["near_consensus"] for item in pairwise),
                "deterministic_candidate": deterministic_values.get(block_id),
                "automatic_selection": False,
                "requires_gold_or_human_adjudication": True,
            }
        )

    katex_version, katex_results = strict_katex(all_candidates, args.node)
    for row in rows:
        for expert in EXPERTS:
            validation = katex_results.get(f"{row['job_id']}:{expert}", {})
            row["experts"][expert]["strict_katex_valid"] = bool(
                validation.get("valid")
            )
            row["experts"][expert]["strict_katex_error"] = validation.get("error")

    expert_metrics = {
        expert: {
            "outputs": len(rows),
            "structure_passed": sum(
                not row["experts"][expert]["structural_risks"] for row in rows
            ),
            "strict_katex_valid": sum(
                row["experts"][expert]["strict_katex_valid"] for row in rows
            ),
            "mean_source_similarity": (
                sum(row["experts"][expert]["source_similarity"] for row in rows)
                / max(1, len(rows))
            ),
        }
        for expert in EXPERTS
    }
    specialist_seconds = (
        sum(float(report.get("elapsed_seconds") or 0) for report in paddle_runtimes)
        + float(unimernet.get("elapsed_seconds") or 0)
        + float(unimernet.get("runtime", {}).get("model_load_seconds") or 0)
        + float(pp_formulanet.get("elapsed_seconds") or 0)
        + float(pp_formulanet.get("runtime", {}).get("model_load_seconds") or 0)
    )
    report = {
        "schema_version": "falconest-formula-multi-expert-consensus-1.0",
        "status": "DIAGNOSTIC_REQUIRES_ADJUDICATION",
        "gold_used": False,
        "holdout": False,
        "score_eligible": False,
        "automatic_replacement_performed": False,
        "katex_version": katex_version,
        "near_consensus_threshold": args.near_consensus,
        "summary": {
            "formula_jobs": len(rows),
            "experts": expert_metrics,
            "jobs_with_any_two_expert_near_consensus": sum(
                row["near_consensus_pairs"] > 0 for row in rows
            ),
            "jobs_with_three_pair_near_consensus": sum(
                row["near_consensus_pairs"] == 3 for row in rows
            ),
            "jobs_without_near_consensus": sum(
                row["near_consensus_pairs"] == 0 for row in rows
            ),
            "deterministic_candidates": len(deterministic_values),
            "automatic_selected": 0,
            "specialist_seconds_including_model_load": specialist_seconds,
            "baseline_plus_specialists_seconds": 268.3504603 + specialist_seconds,
            "hard_budget_seconds": 1800,
            "within_100_page_budget": 268.3504603 + specialist_seconds < 1800,
        },
        "items": rows,
        "claim_boundary": (
            "Agreement and strict KaTeX renderability are Gold-free triage signals, not exact "
            "formula correctness. Every item remains unselected until independent adjudication."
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
