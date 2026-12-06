from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(run_dir: Path, browser_report_path: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    browser_report_path = browser_report_path.resolve()
    document_path = run_dir / "document.json"
    html_path = run_dir / "document.html"
    experiment_path = run_dir / "formula-visual-fallback-experiment.json"
    document = _read(document_path)
    experiment = _read(experiment_path)
    browser = _read(browser_report_path)
    routing = document.get("routing")
    if not isinstance(routing, dict):
        raise ValueError("document routing metadata is missing")
    if int(routing.get("block_count") or 0) != len(document.get("blocks", [])):
        raise ValueError("routing block count does not match document")
    stages = routing.get("stage_counts")
    if not isinstance(stages, dict) or sum(int(value) for value in stages.values()) != int(
        routing["block_count"]
    ):
        raise ValueError("routing stage counts do not cover every block")
    if routing.get("semantic_candidate_replacements") != 0:
        raise ValueError("candidate performs semantic replacement without Gold")
    if browser.get("input_sha256") != _sha256(html_path):
        raise ValueError("browser report does not audit this HTML artifact")
    if browser.get("status") != "PASSED" or not all(
        value is True for value in browser.get("gates", {}).values()
    ):
        raise ValueError("browser contract did not pass every gate")
    if experiment.get("gold_used") or experiment.get("holdout_used"):
        raise ValueError("development candidate must not use Gold or holdout")

    return {
        "schema_version": "1.0",
        "status": "EXPERIMENTAL_NOT_PROMOTED",
        "candidate": "paddle-vllm-045-100p-confidence-routed-v6",
        "source": document.get("source", {}),
        "run": str(run_dir),
        "artifacts": {
            "document_json": str(document_path),
            "document_json_sha256": _sha256(document_path),
            "html": str(html_path),
            "html_sha256": _sha256(html_path),
            "browser_report": str(browser_report_path),
            "browser_report_sha256": _sha256(browser_report_path),
        },
        "routing": routing,
        "formula_presentation": {
            "formula_blocks": int(
                browser["browsers"][0]["structure"]["formulaBlocks"]
            ),
            "rendered_katex": int(
                browser["browsers"][0]["structure"]["renderedKatex"]
            ),
            "source_fallbacks": int(
                browser["browsers"][0]["structure"]["formulaVisualFallbacks"]
            ),
            "review_only_copy_blocks": int(
                browser["browsers"][0]["structure"]["reviewOnlyCopyBlocks"]
            ),
            "complete": bool(
                browser["gates"][
                    "every_formula_block_has_katex_or_source_fallback"
                ]
                and browser["gates"]["every_formula_source_fallback_loaded"]
            ),
            "semantic_accuracy_proved": False,
        },
        "browser_contract": {
            "status": browser["status"],
            "browsers": [
                {
                    "name": item["browser"],
                    "version": item["version"],
                    "blocks": item["structure"]["blocks"],
                    "copy_controls": item["structure"]["buttons"],
                    "replacement_characters": item["structure"][
                        "replacementCharacters"
                    ],
                }
                for item in browser["browsers"]
            ],
            "gates": browser["gates"],
        },
        "validation": {
            "summary": experiment.get("validation_summary", {}),
            "metrics": experiment.get("validation_metrics", {}),
        },
        "gold_used": False,
        "holdout_used": False,
        "score_eligible": False,
        "promoted": False,
        "blocking_gaps": [
            "confidence thresholds are not frozen before independent Gold",
            "five routed formula regions still require Gold or human review",
            "formula visual fallback proves presentation, not semantics",
            "frozen holdout has not been opened",
        ],
        "claim_boundary": (
            "This candidate proves a primary-preserving routing and abstention "
            "contract on one real 100-page development document. It performs "
            "zero semantic candidate replacements and passes the Windows "
            "browser behavior gates. It does not prove semantic accuracy, "
            "promotion readiness, macOS compatibility or holdout performance."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("browser_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = build(args.run_dir, args.browser_report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "output": str(args.output.resolve()),
                "status": result["status"],
                "routing": result["routing"],
                "formula_presentation": result["formula_presentation"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
