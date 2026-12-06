from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmarks.tools.evaluate_omnidocbench_official import evaluate


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify_predictions(seal: dict[str, Any], predictions_root: Path) -> None:
    for method in seal["methods"]:
        method_root = predictions_root / method["id"]
        for record in method["predictions"]:
            path = method_root / record["name"]
            if _sha(path) != record["sha256"]:
                raise RuntimeError(f"Sealed prediction changed: {method['id']}/{path.name}")


def score(
    freeze_path: Path,
    seal_path: Path,
    full_gold: Path,
    config: Path,
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite score output: {output}")
    freeze = _read(freeze_path)
    seal = _read(seal_path)
    if freeze["status"] != "STRATEGY_FROZEN_GOLD_UNOPENED":
        raise ValueError("Invalid freeze status")
    if seal["status"] != "PREDICTIONS_SEALED_GOLD_UNOPENED":
        raise ValueError("Predictions were not sealed before Gold")
    if _sha(freeze_path) != seal["freeze_sha256"]:
        raise RuntimeError("Freeze record changed after prediction sealing")
    if _sha(full_gold) != freeze["annotation_sha256_bytes_only"]:
        raise RuntimeError("Gold release hash changed")
    predictions_root = seal_path.parent / "predictions"
    _verify_predictions(seal, predictions_root)

    case = _read(Path(freeze["case"]))
    output.mkdir(parents=True)
    access = {
        "status": "GOLD_OPENED_AFTER_PREDICTIONS_SEALED",
        "opened_at": datetime.now(UTC).isoformat(),
        "freeze_sha256": _sha(freeze_path),
        "prediction_seal_sha256": _sha(seal_path),
        "gold_sha256": _sha(full_gold),
    }
    (output / "gold-access.json").write_text(
        json.dumps(access, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    full = _read(full_gold)
    by_name = {
        Path(str(item["page_info"]["image_path"])).with_suffix(".md").name: item
        for item in full
    }
    names = [page["prediction_name"] for page in case["pages"]]
    if len(names) != len(set(names)):
        raise ValueError("Holdout prediction names are not unique")
    missing_gold = [name for name in names if name not in by_name]
    if missing_gold:
        raise KeyError(f"Gold pages missing: {missing_gold}")
    subset = [by_name[name] for name in names]
    subset_path = output / "holdout-ground-truth.json"
    subset_path.write_text(
        json.dumps(subset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    reports = []
    for method in seal["methods"]:
        method_root = output / method["id"]
        report_path = output / f"{method['id']}-official-report.json"
        report = evaluate(
            predictions_root / method["id"],
            subset_path,
            config,
            method_root,
            report_path,
            conversion_experiment_path=seal_path,
            timeout_seconds=7200,
            split="holdout",
            frozen_holdout_used=True,
        )
        reports.append(
            {
                "id": method["id"],
                "status": report["status"],
                "report": str(report_path.resolve()),
                "report_sha256": _sha(report_path),
                "official_summary": report["official_summary"],
            }
        )
    result = {
        "schema_version": "omnidocbench-holdout-round-result-v1",
        "status": "HOLDOUT_OPENED_AND_RESULTS_SEALED",
        "round_id": freeze["round_id"],
        "page_count": len(subset),
        "opened_once": True,
        "same_round_tuning_allowed": False,
        "gold_sha256": _sha(full_gold),
        "subset_gold_sha256": _sha(subset_path),
        "methods": reports,
        "promotion_blocked_until_human_gold": True,
        "claim_boundary": (
            "This is the one-shot frozen holdout result for the precommitted methods. "
            "It cannot be used to tune and rescore the same round. Human Gold remains "
            "required for claims of perfect transcription."
        ),
    }
    result_path = output / "round-result.json"
    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", required=True, type=Path)
    parser.add_argument("--prediction-seal", required=True, type=Path)
    parser.add_argument("--full-gold", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = score(
        args.freeze.resolve(),
        args.prediction_seal.resolve(),
        args.full_gold.resolve(),
        args.config.resolve(),
        args.output.resolve(),
    )
    print(json.dumps({"status": result["status"], "methods": len(result["methods"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
