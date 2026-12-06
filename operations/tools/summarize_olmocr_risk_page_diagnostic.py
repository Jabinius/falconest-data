from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _profile(name: str, report: dict[str, Any], seconds: float) -> dict[str, Any]:
    summary = report.get("summary", {})
    return {
        "name": name,
        "passed": int(summary.get("passed") or 0),
        "tests": int(summary.get("total_tests") or 0),
        "score": float(summary.get("score") or 0),
        "by_category": summary.get("by_category", {}),
        "by_test_type": summary.get("by_test_type", {}),
        "missing_pages": int(summary.get("missing_page_count") or 0),
        "invalid_utf8_pages": int(summary.get("invalid_utf8_page_count") or 0),
        "evaluation_errors": int(summary.get("evaluation_error_count") or 0),
        "seconds_7p": seconds,
        "linear_seconds_100p": seconds / 7 * 100,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize opened olmOCR routing diagnostics.")
    parser.add_argument("sealed_report", type=Path)
    parser.add_argument("paddle_report", type=Path)
    parser.add_argument("v15_report", type=Path)
    parser.add_argument("glm_override_report", type=Path)
    parser.add_argument("paddle_experiment", type=Path)
    parser.add_argument("v15_experiment", type=Path)
    parser.add_argument("glm_experiment", type=Path)
    parser.add_argument("risk_dev", type=Path)
    parser.add_argument("risk_opened", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sealed = _read(args.sealed_report)
    paddle = _read(args.paddle_report)
    v15 = _read(args.v15_report)
    glm_override = _read(args.glm_override_report)
    paddle_exp = _read(args.paddle_experiment)
    v15_exp = _read(args.v15_experiment)
    glm_exp = _read(args.glm_experiment)
    risk_dev = _read(args.risk_dev)
    risk_opened = _read(args.risk_opened)
    v15_seconds = float(v15_exp.get("elapsed_seconds") or 0)
    glm_seconds = float(glm_exp.get("runtime", {}).get("elapsed_seconds") or 0)
    profiles = [
        _profile("sealed-v1.4-page-fusion", sealed, 61.546927600000345),
        _profile("paddle-all-pages", paddle, float(paddle_exp.get("elapsed_seconds") or 0)),
        _profile("v1.5-risk-page-fusion", v15, v15_seconds),
        _profile("v1.5-plus-glm450-dense-tiny", glm_override, v15_seconds + glm_seconds),
    ]
    dense_dev = [
        document.get("id")
        for document in risk_dev.get("documents", [])
        if any(page.get("risks", {}).get("dense_tiny_raster") for page in document.get("pages", []))
    ]
    dense_opened = [
        document.get("id")
        for document in risk_opened.get("documents", [])
        if any(page.get("risks", {}).get("dense_tiny_raster") for page in document.get("pages", []))
    ]
    best = profiles[-1]
    result = {
        "schema_version": "olmocr-opened-routing-diagnostic-v1",
        "status": "DIAGNOSTIC_NOT_HOLDOUT",
        "promotion_eligible": False,
        "profiles": profiles,
        "gains": {
            "v15_vs_sealed_passes": profiles[2]["passed"] - profiles[0]["passed"],
            "glm450_vs_v15_passes": profiles[3]["passed"] - profiles[2]["passed"],
            "best_vs_sealed_passes": profiles[3]["passed"] - profiles[0]["passed"],
        },
        "dense_tiny_raster_policy": {
            "ink_ratio_min": 0.30,
            "components_per_megapixel_min": 4000,
            "or_active_row_ratio_min": 0.98,
            "requires_missing_text_layer": True,
            "dev_selected": dense_dev,
            "dev_selected_count": len(dense_dev),
            "opened_diagnostic_selected": dense_opened,
            "opened_diagnostic_selected_count": len(dense_opened),
            "gold_used_to_generate_features": False,
        },
        "best_diagnostic": best,
        "time_budget": {
            "hard_seconds_100p": 1800,
            "linear_seconds_100p": best["linear_seconds_100p"],
            "linear_within_budget": best["linear_seconds_100p"] < 1800,
            "actual_100_page_run": False,
        },
        "glm450": {
            "selected_pages": glm_exp.get("selected_pages", []),
            "dpi": glm_exp.get("runtime", {}).get("dpi"),
            "seconds": glm_seconds,
            "peak_vram_bytes": glm_exp.get("runtime", {}).get("peak_vram_bytes"),
            "gold_used": glm_exp.get("policy", {}).get("gold_used"),
        },
        "remaining_failures": {
            name: int(item.get("failed") or 0)
            for name, item in best.get("by_category", {}).items()
            if int(item.get("failed") or 0) > 0
        },
        "claim_boundary": (
            "All profiles use the already-opened and sealed seven-page round-1 diagnostic set. "
            "The 100-page time is a linear extrapolation, not an actual 100-page run. These "
            "results may guide development but cannot support promotion or holdout claims."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"score": best["score"], "linear_seconds_100p": best["linear_seconds_100p"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
