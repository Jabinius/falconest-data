"""Create a truthful comparison for several full-PDF workflow runs."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/linear-algebra-strang-5e-three-workflow-comparison-v1.json"


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_record(run_path: Path, evaluation_path: Path, label: str, *, wall_seconds: float | None = None) -> dict[str, Any]:
    run = read(run_path)
    evaluation = read(evaluation_path)
    return {
        "label": label,
        "run": {
            "path": str(run_path.resolve()),
            "status": run.get("status"),
            "framework": run.get("framework"),
            "version": run.get("version"),
            "mode": run.get("mode"),
            "execution_profile": run.get("execution_profile", "local"),
            "offline": run.get("offline"),
            "elapsed_seconds": run.get("elapsed_seconds"),
            "wall_seconds_including_renormalize": wall_seconds,
            "source_sha256": run.get("source_sha256"),
        },
        "source_evaluation": {
            "path": str(evaluation_path.resolve()),
            "status": evaluation.get("status"),
            "quality_tier": evaluation.get("quality_tier"),
            "integrity": evaluation.get("integrity"),
            "metrics": evaluation.get("metrics"),
        },
    }


def build(output: Path) -> dict[str, Any]:
    gt = ROOT / "benchmarks/gold-candidates/linear-algebra-strang-5e-source-ground-truth-v1.json"
    source = read(gt)["source"]
    records = [
        run_record(
            ROOT / "benchmarks/runs/linear-algebra-strang-5e-hybrid-20260808/linear-algebra-strang-5e-hybrid-20260808/run.json",
            ROOT / "benchmarks/reports/linear-algebra-strang-5e-hybrid-source-evaluation-v1.json",
            "hybrid-workflow/offline-routed",
        ),
        run_record(
            ROOT / "benchmarks/runs/linear-algebra-strang-5e-paddle-20260808/linear-algebra-strang-5e-paddle-20260808/run.json",
            ROOT / "benchmarks/reports/linear-algebra-strang-5e-paddle-source-evaluation-v1.json",
            "paddleocr-vl/paddle-vl-vllm",
        ),
        run_record(
            ROOT / "benchmarks/runs/linear-algebra-strang-5e-mineru-pipeline-ocr-20260808/linear-algebra-strang-5e-mineru-pipeline-ocr-20260808/run.json",
            ROOT / "benchmarks/reports/linear-algebra-strang-5e-mineru-pipeline-ocr-source-evaluation-v1.json",
            "mineru/pipeline-ocr",
            wall_seconds=3725.321,
        ),
    ]
    failure_path = ROOT / "benchmarks/reports/linear-algebra-strang-5e-mineru-hybrid-high-timeout-20260808.json"
    result = {
        "schema_version": "falconest-pdf-workflow-comparison-v1",
        "status": "NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "source": source,
        "ground_truth": {
            "path": str(gt.resolve()),
            "status": read(gt).get("status"),
            "semantic_gold": False,
            "claim_boundary": "The PDF-derived draft is evidence, not human semantic Gold; formula CDM and table TEDS are unavailable until independent review.",
        },
        "workflows": records,
        "additional_attempts": [
            {
                "label": "mineru/hybrid-high",
                "failure_evidence": str(failure_path.resolve()),
                "status": "FAILED_TIMEOUT_NO_OUTPUT",
                "scoreable": False,
            }
        ],
        "interpretation": {
            "best_source_text_proxy": "hybrid-workflow/offline-routed",
            "best_formula_coverage_proxy": "paddleocr-vl/paddle-vl-vllm",
            "best_table_coverage_proxy": "paddleocr-vl/paddle-vl-vllm",
            "best_image_block_coverage_proxy": "hybrid-workflow/offline-routed",
            "not_a_claim_of_semantic_sota": True,
        },
        "next_required_evidence": [
            "Independently review the 30-page stratified queue and create at least two-agreement human Gold files.",
            "Provide human-reviewed LaTeX and HTML table truth before publishing CDM/TEDS for this textbook.",
            "Run OmniDocBench's official evaluator only on its own annotated pages; this book is not an official OmniDocBench split.",
            "Investigate 22 empty Paddle blocks and the lower MinerU OCR source-text agreement before promotion.",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = output.with_suffix(".md")
    lines = [
        "# Linear Algebra textbook: three local workflow comparison",
        "",
        f"Source: `{source['file_name']}`, {source['page_count']} pages, SHA-256 `{source['sha256']}`.",
        "",
        "This report uses a source-derived draft (not human semantic Gold). Values below are structural/source-consistency diagnostics, not OmniDocBench scores.",
        "",
        "| Workflow | Run status | Source token similarity | Formula blocks | Table blocks | Image blocks | Page coverage | Elapsed |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in records:
        run = item["run"]
        metrics = item["source_evaluation"]["metrics"]
        integrity = item["source_evaluation"]["integrity"]
        elapsed = run.get("elapsed_seconds") or run.get("wall_seconds_including_renormalize")
        lines.append(
            f"| {item['label']} | {run.get('status')} | {metrics.get('weighted_source_text_sequence_similarity'):.4f} | {metrics.get('predicted_formula_block_count')} | {metrics.get('predicted_table_block_count', metrics.get('predicted_block_types', {}).get('table', 0))} | {metrics.get('predicted_image_block_count')} | {integrity.get('page_coverage'):.3f} | {elapsed:.1f}s |"
        )
    lines += [
        "",
        "Formula CDM and table TEDS are `NOT_AVAILABLE` because no independently reviewed LaTeX/HTML Gold exists for this book.",
        "MinerU `hybrid-high` timed out before writing predictions; see the JSON failure evidence and do not interpret it as a quality score.",
    ]
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = build(args.output.resolve())
    print(json.dumps({"status": result["status"], "workflows": [item["label"] for item in result["workflows"]]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
