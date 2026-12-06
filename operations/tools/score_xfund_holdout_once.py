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


def score(
    prediction_seal_path: Path,
    sealed_gold_path: Path,
    access_log_path: Path,
    run_root: Path,
    output_path: Path,
) -> dict[str, Any]:
    prediction_seal_path = prediction_seal_path.resolve()
    sealed_gold_path = sealed_gold_path.resolve()
    access_log_path = access_log_path.resolve()
    run_root = run_root.resolve()
    output_path = output_path.resolve()
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite holdout score: {output_path}")
    prediction_seal = _read(prediction_seal_path)
    access_log = _read(access_log_path)
    if prediction_seal.get("status") != "SEALED_READY_FOR_ONE_TIME_GOLD_OPEN":
        raise ValueError("Predictions are not sealed for Gold access")
    if prediction_seal.get("gold_opened") is not False or prediction_seal.get("score_generated") is not False:
        raise ValueError("Prediction seal already records Gold access or score generation")
    if prediction_seal.get("run_root") != _relative(run_root):
        raise ValueError("Run root does not match prediction seal")
    if access_log.get("events"):
        raise ValueError("Gold was already opened; rescoring is prohibited")
    if prediction_seal.get("gold_access_log_sha256_before_open") != _sha(access_log_path):
        raise ValueError("Gold access log changed after prediction sealing")

    scorer_path = Path(__file__).resolve()
    opened_at = datetime.now(UTC).isoformat()
    event = {
        "event": "GOLD_OPENED_FOR_SCORING",
        "status": "SCORING_IN_PROGRESS",
        "opened_at": opened_at,
        "prediction_seal": _relative(prediction_seal_path),
        "prediction_seal_sha256": _sha(prediction_seal_path),
        "scorer": _relative(scorer_path),
        "scorer_sha256": _sha(scorer_path),
    }
    access_log["status"] = "OPENED_FOR_SCORING"
    access_log["events"] = [event]
    _write(access_log_path, access_log)

    sealed_gold = _read(sealed_gold_path)
    if sealed_gold.get("status") != "SEALED_NOT_OPENED_FOR_SCORING" or sealed_gold.get("opened_for_scoring") is not False:
        raise ValueError("Sealed Gold identity is invalid")
    gold_pages = []
    for item in sealed_gold.get("pages", []):
        record = item.get("official_record", {})
        gold_pages.append(
            {
                "page": int(item["page"]),
                "language": str(item["language"]),
                "annotations": record.get("document", []),
            }
        )
    if len(gold_pages) != int(prediction_seal["pages"]):
        raise ValueError("Sealed Gold page count does not match prediction seal")
    evaluated = evaluate_run(run_root, gold_pages)
    result = {
        "schema_version": "falconest-xfund-holdout-score-1.0",
        "status": "SEALED_HOLDOUT_SCORED_ONCE",
        "created_at": datetime.now(UTC).isoformat(),
        "prediction_seal": _relative(prediction_seal_path),
        "prediction_seal_sha256": _sha(prediction_seal_path),
        "sealed_gold": _relative(sealed_gold_path),
        "sealed_gold_sha256": _sha(sealed_gold_path),
        "gold_used_for_generation": False,
        "gold_used_for_scoring": True,
        "score_attempt": 1,
        "rescoring_allowed": False,
        "holdout": True,
        "full_richtext_score_eligible": False,
        "acceptance_threshold_frozen_before_score": False,
        "acceptance_decision": "NOT_DEFINED_BEFORE_SCORE",
        "result": evaluated,
        "claim_boundary": (
            "This one-time holdout score covers official XFUND annotated text spans and "
            "endpoint-text coverage only. No acceptance threshold was frozen beforehand, so "
            "the result cannot be labeled pass/fail. It does not score full reading order, "
            "table topology, style, native controls, or image semantics."
        ),
    }
    _write(output_path, result)
    event["status"] = "SCORING_COMPLETED"
    event["completed_at"] = datetime.now(UTC).isoformat()
    event["score_report"] = _relative(output_path)
    event["score_report_sha256"] = _sha(output_path)
    access_log["status"] = "SCORING_COMPLETED_NO_RESCORE"
    access_log["events"] = [event]
    _write(access_log_path, access_log)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Open and score an XFUND holdout exactly once.")
    parser.add_argument("--prediction-seal", required=True, type=Path)
    parser.add_argument("--sealed-gold", required=True, type=Path)
    parser.add_argument("--access-log", required=True, type=Path)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = score(args.prediction_seal, args.sealed_gold, args.access_log, args.run_root, args.output)
    overall = result["result"]["overall"]
    print(json.dumps({
        "output": str(args.output),
        "status": result["status"],
        "strict_span_recall": overall["strict_span_recall"],
        "fuzzy_90_span_recall": overall["fuzzy_90_span_recall"],
        "pages": result["result"]["pages"],
        "represented_pages": result["result"]["represented_pages"],
        "rescore_allowed": result["rescoring_allowed"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
