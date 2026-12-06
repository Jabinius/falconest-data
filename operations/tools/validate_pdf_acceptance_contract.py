from __future__ import annotations

import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_PATH = (
    PROJECT_ROOT
    / "benchmarks"
    / "policies"
    / "pdf-richtext-acceptance-contract-v1.json"
)


def main() -> int:
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    dimensions = contract.get("required_dimensions", [])
    gates = contract.get("non_quality_gates", [])
    evidence = contract.get("evidence", [])
    dimension_ids = [str(item.get("id") or "") for item in dimensions]
    gate_ids = [str(item.get("id") or "") for item in gates]
    missing_evidence = [
        value for value in evidence if not (PROJECT_ROOT / value).is_file()
    ]
    errors: list[str] = []
    if contract.get("status") != "FROZEN_DEFINITION_NOT_YET_SATISFIED":
        errors.append("status must preserve the unsatisfied state")
    if contract.get("budget", {}).get("maximum_wall_seconds") != 1800:
        errors.append("100-page wall budget must be 1800 seconds")
    if contract.get("budget", {}).get("includes_cold_start") is not True:
        errors.append("cold start must be included")
    if contract.get("result_model", {}).get("states") != [
        "PASS",
        "FAIL",
        "UNMEASURED",
    ]:
        errors.append("result states must be PASS/FAIL/UNMEASURED")
    required_dimensions = {
        "input_integrity",
        "text_semantics",
        "formula_semantics",
        "table_semantics",
        "image_semantics",
        "reading_order",
        "visual_fidelity",
        "richtext_editability",
        "segmented_copy",
        "encoding",
    }
    if set(dimension_ids) != required_dimensions:
        errors.append("required dimensions are incomplete or duplicated")
    required_gates = {
        "runtime",
        "resource",
        "platform",
        "provenance",
        "holdout_integrity",
    }
    if set(gate_ids) != required_gates:
        errors.append("non-quality gates are incomplete or duplicated")
    formula = next(
        (item for item in dimensions if item.get("id") == "formula_semantics"),
        {},
    )
    forbidden = set(formula.get("forbidden_proxies", []))
    if not {"KaTeX renderability", "source-image fallback"}.issubset(forbidden):
        errors.append("formula proxy prohibition is incomplete")
    promotion = contract.get("promotion_policy", {})
    if promotion.get("development_scores_may_promote") is not False:
        errors.append("development data must not promote")
    if promotion.get("universal_100_percent_claim") != "PROHIBITED":
        errors.append("universal 100 percent claim must be prohibited")
    if contract.get("current_evidence_snapshot", {}).get("overall") != "NOT_READY":
        errors.append("current evidence must not be marked ready")
    if missing_evidence:
        errors.append(f"missing evidence: {missing_evidence}")
    report = {
        "contract": str(CONTRACT_PATH.relative_to(PROJECT_ROOT)),
        "dimensions": len(dimensions),
        "gates": len(gates),
        "evidence_files": len(evidence),
        "missing_evidence": missing_evidence,
        "errors": errors,
        "valid": not errors,
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
