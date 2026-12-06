from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from operations.tools.evaluate_xfund_multilingual_forms_matrix import evaluate_run


ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    resolved = path.resolve()
    try:
        value = resolved.relative_to(ROOT)
    except ValueError:
        value = resolved
    return str(value).replace("\\", "/")


def _gold_pages(sealed_gold: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "page": int(item["page"]),
            "language": str(item["language"]),
            "annotations": item.get("official_record", {}).get("document", []),
        }
        for item in sealed_gold.get("pages", [])
    ]


def score_matrix(
    strategy_path: Path,
    sealed_gold_path: Path,
    access_log_path: Path,
    entries: list[tuple[str, Path, Path]],
    output_path: Path,
) -> dict[str, Any]:
    strategy_path = strategy_path.resolve()
    sealed_gold_path = sealed_gold_path.resolve()
    access_log_path = access_log_path.resolve()
    output_path = output_path.resolve()
    entries = [(name, seal.resolve(), run.resolve()) for name, seal, run in entries]
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite holdout score: {output_path}")
    if len(entries) < 2 or len({name for name, _, _ in entries}) != len(entries):
        raise ValueError("At least two uniquely named candidates are required")
    strategy = _read(strategy_path)
    contract = strategy.get("acceptance_contract", {})
    if contract.get("frozen_before_predictions") is not True:
        raise ValueError("Acceptance contract was not frozen before prediction")
    access_log = _read(access_log_path)
    if access_log.get("events"):
        raise ValueError("Gold was already opened; rescoring is prohibited")
    strategy_hash = _sha(strategy_path)
    seals: dict[str, dict[str, Any]] = {}
    for name, seal_path, run_root in entries:
        seal = _read(seal_path)
        if seal.get("status") != "SEALED_READY_FOR_ONE_TIME_GOLD_OPEN":
            raise ValueError(f"Candidate {name} prediction is not sealed")
        if seal.get("strategy_sha256") != strategy_hash:
            raise ValueError(f"Candidate {name} uses a different strategy")
        if seal.get("run_root") != _relative(run_root):
            raise ValueError(f"Candidate {name} run root does not match its seal")
        if seal.get("gold_access_log_sha256_before_open") != _sha(access_log_path):
            raise ValueError(f"Candidate {name} was sealed against another Gold log state")
        seals[name] = seal

    scorer_path = Path(__file__).resolve()
    event = {
        "event": "GOLD_OPENED_FOR_MATRIX_SCORING",
        "status": "SCORING_IN_PROGRESS",
        "opened_at": datetime.now(UTC).isoformat(),
        "strategy": _relative(strategy_path),
        "strategy_sha256": strategy_hash,
        "prediction_seals": [
            {"candidate": name, "path": _relative(path), "sha256": _sha(path)}
            for name, path, _ in entries
        ],
        "scorer": _relative(scorer_path),
        "scorer_sha256": _sha(scorer_path),
    }
    access_log["status"] = "OPENED_FOR_MATRIX_SCORING"
    access_log["events"] = [event]
    _write(access_log_path, access_log)

    sealed_gold = _read(sealed_gold_path)
    if sealed_gold.get("status") != "SEALED_NOT_OPENED_FOR_SCORING" or sealed_gold.get("opened_for_scoring") is not False:
        raise ValueError("Sealed Gold identity is invalid")
    gold_pages = _gold_pages(sealed_gold)
    if len(gold_pages) != int(strategy["pages"]):
        raise ValueError("Gold page count does not match strategy")
    results: dict[str, dict[str, Any]] = {}
    for name, _, run_root in entries:
        evaluated = evaluate_run(run_root, gold_pages)
        overall = evaluated["overall"]
        seal = seals[name]
        gates = {
            "strict_span_recall": float(overall["strict_span_recall"] or 0)
            >= float(contract["minimum_strict_span_recall"]),
            "fuzzy_90_span_recall": float(overall["fuzzy_90_span_recall"] or 0)
            >= float(contract["minimum_fuzzy_90_span_recall"]),
            "represented_pages": int(evaluated["represented_pages"])
            == int(contract["required_represented_pages"]),
            "unicode_replacement_characters": int(evaluated["replacement_characters"])
            <= int(contract["maximum_unicode_replacement_characters"]),
            "wall_seconds": float(seal.get("wall_seconds") or float("inf"))
            <= float(contract["maximum_wall_seconds"]),
        }
        results[name] = {
            "prediction_seal": _relative(next(path for entry_name, path, _ in entries if entry_name == name)),
            "wall_seconds": seal.get("wall_seconds"),
            "gates": gates,
            "absolute_gates_passed": all(gates.values()),
            **evaluated,
        }
    reference_name = str(contract["reference_candidate"])
    test_name = str(contract["test_candidate"])
    if reference_name not in results or test_name not in results:
        raise ValueError("Frozen reference/test candidates are missing from the matrix")
    reference_strict = float(results[reference_name]["overall"]["strict_span_recall"] or 0)
    test_strict = float(results[test_name]["overall"]["strict_span_recall"] or 0)
    margin = float(contract["strict_span_noninferiority_margin"])
    noninferiority = test_strict >= reference_strict - margin
    test_passed = bool(results[test_name]["absolute_gates_passed"] and noninferiority)
    ranking = sorted(
        results,
        key=lambda name: (
            float(results[name]["overall"]["strict_span_recall"] or 0),
            float(results[name]["overall"]["fuzzy_90_span_recall"] or 0),
            -float(results[name]["wall_seconds"] or float("inf")),
        ),
        reverse=True,
    )
    report = {
        "schema_version": "falconest-xfund-holdout-matrix-score-1.0",
        "status": (
            "ACCEPTANCE_PASSED_XFUND_TEXT_SCOPE_ONLY"
            if test_passed
            else "ACCEPTANCE_FAILED_XFUND_TEXT_SCOPE"
        ),
        "created_at": datetime.now(UTC).isoformat(),
        "strategy": _relative(strategy_path),
        "strategy_sha256": strategy_hash,
        "sealed_gold": _relative(sealed_gold_path),
        "sealed_gold_sha256": _sha(sealed_gold_path),
        "gold_used_for_generation": False,
        "gold_used_for_scoring": True,
        "score_attempt": 1,
        "rescoring_allowed": False,
        "holdout": True,
        "acceptance_contract": contract,
        "results": results,
        "comparison": {
            "reference_candidate": reference_name,
            "test_candidate": test_name,
            "reference_strict_span_recall": reference_strict,
            "test_strict_span_recall": test_strict,
            "test_minus_reference_percentage_points": (test_strict - reference_strict) * 100,
            "allowed_noninferiority_margin_percentage_points": margin * 100,
            "noninferiority_passed": noninferiority,
            "test_absolute_gates_passed": results[test_name]["absolute_gates_passed"],
            "test_acceptance_passed": test_passed,
        },
        "ranking": ranking,
        "full_richtext_score_eligible": False,
        "automatic_full_framework_promotion": False,
        "claim_boundary": (
            "The acceptance decision applies only to official XFUND annotated-text coverage, "
            "page completeness, Unicode replacement characters, and measured 20-page time. "
            "It does not score full reading order, table topology, formulas, style, native "
            "controls, or image semantics and cannot promote the complete PDF framework."
        ),
    }
    _write(output_path, report)
    event["status"] = "SCORING_COMPLETED"
    event["completed_at"] = datetime.now(UTC).isoformat()
    event["score_report"] = _relative(output_path)
    event["score_report_sha256"] = _sha(output_path)
    access_log["status"] = "SCORING_COMPLETED_NO_RESCORE"
    access_log["events"] = [event]
    _write(access_log_path, access_log)
    return report


def _entry(value: str) -> tuple[str, Path, Path]:
    parts = value.split("|", 2)
    if len(parts) != 3 or not all(part.strip() for part in parts):
        raise argparse.ArgumentTypeError("entry must be NAME|PREDICTION_SEAL|RUN_ROOT")
    return parts[0].strip(), Path(parts[1].strip()), Path(parts[2].strip())


def main() -> int:
    parser = argparse.ArgumentParser(description="Score a frozen XFUND candidate matrix exactly once.")
    parser.add_argument("--strategy", required=True, type=Path)
    parser.add_argument("--sealed-gold", required=True, type=Path)
    parser.add_argument("--access-log", required=True, type=Path)
    parser.add_argument("--entry", required=True, action="append", type=_entry)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = score_matrix(args.strategy, args.sealed_gold, args.access_log, args.entry, args.output)
    compact = {
        name: {
            "strict": value["overall"]["strict_span_recall"],
            "fuzzy_90": value["overall"]["fuzzy_90_span_recall"],
            "wall_seconds": value["wall_seconds"],
            "absolute_gates_passed": value["absolute_gates_passed"],
        }
        for name, value in report["results"].items()
    }
    print(json.dumps({
        "output": str(args.output),
        "status": report["status"],
        "results": compact,
        "comparison": report["comparison"],
        "ranking": report["ranking"],
        "rescore_allowed": report["rescoring_allowed"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
