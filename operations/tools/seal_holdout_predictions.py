from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    resolved = path.resolve()
    try:
        value = resolved.relative_to(ROOT)
    except ValueError:
        value = resolved
    return str(value).replace("\\", "/")


def seal(
    strategy_path: Path,
    candidate_path: Path,
    run_root: Path,
    resource_report_path: Path,
    access_log_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    paths = [strategy_path, candidate_path, run_root, resource_report_path, access_log_path, output_path]
    strategy_path, candidate_path, run_root, resource_report_path, access_log_path, output_path = [
        path.resolve() for path in paths
    ]
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite prediction seal: {output_path}")
    strategy = _read(strategy_path)
    candidate = _read(candidate_path)
    access_log = _read(access_log_path)
    if strategy.get("status") != "FROZEN_AWAITING_PREDICTIONS" or strategy.get("gold_opened") is not False:
        raise ValueError("Holdout strategy is not eligible for prediction sealing")
    if candidate.get("status") != "CANDIDATE_FROZEN_AWAITING_PREDICTIONS" or candidate.get("gold_opened") is not False:
        raise ValueError("Candidate was not frozen before prediction")
    if candidate.get("strategy_sha256") != _sha(strategy_path):
        raise ValueError("Candidate/strategy hash mismatch")
    if access_log.get("events"):
        raise ValueError("Gold access log is not empty; predictions cannot be sealed after Gold access")
    if not run_root.is_dir() or not resource_report_path.is_file():
        raise FileNotFoundError("Prediction run or resource report is missing")

    run = _read(run_root / "run.json")
    document = _read(run_root / "document.json")
    validation = _read(run_root / "validation/report.json")
    expected_pages = int(strategy["pages"])
    source_pages = int(document.get("source", {}).get("page_count") or 0)
    represented_pages = {
        int(block["page"])
        for block in document.get("blocks", [])
        if isinstance(block, dict) and isinstance(block.get("page"), int)
    }
    required = ["document.json", "document.html", "document.md", "document.txt", "run.json", "validation/report.json"]
    missing = [value for value in required if not (run_root / value).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required prediction artifacts: {missing}")
    if source_pages != expected_pages or represented_pages != set(range(1, expected_pages + 1)):
        raise ValueError(
            f"Prediction page coverage mismatch: source={source_pages}, represented={len(represented_pages)}, expected={expected_pages}"
        )
    files = []
    aggregate = hashlib.sha256()
    for path in sorted((value for value in run_root.rglob("*") if value.is_file()), key=lambda value: str(value.relative_to(run_root))):
        relative = str(path.relative_to(run_root)).replace("\\", "/")
        digest = _sha(path)
        files.append({"path": relative, "bytes": path.stat().st_size, "sha256": digest})
        aggregate.update(relative.encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(digest.encode("ascii"))
        aggregate.update(b"\n")
    resource = _read(resource_report_path)
    result = {
        "schema_version": "falconest-holdout-prediction-seal-1.0",
        "status": "SEALED_READY_FOR_ONE_TIME_GOLD_OPEN",
        "created_at": datetime.now(UTC).isoformat(),
        "strategy": _relative(strategy_path),
        "strategy_sha256": _sha(strategy_path),
        "candidate_freeze": _relative(candidate_path),
        "candidate_freeze_sha256": _sha(candidate_path),
        "run_root": _relative(run_root),
        "run_id": run.get("run_id"),
        "framework": run.get("framework"),
        "version": run.get("version"),
        "mode": run.get("mode"),
        "run_status": run.get("status"),
        "source_sha256": run.get("source_sha256"),
        "pages": expected_pages,
        "represented_pages": len(represented_pages),
        "artifact_file_count": len(files),
        "artifact_aggregate_sha256": aggregate.hexdigest(),
        "artifacts": files,
        "resource_report": _relative(resource_report_path),
        "resource_report_sha256": _sha(resource_report_path),
        "wall_seconds": resource.get("runtime", {}).get("wall_seconds"),
        "timeout_seconds": resource.get("runtime", {}).get("timeout_seconds"),
        "validation": validation.get("summary", {}),
        "gold_access_log": _relative(access_log_path),
        "gold_access_log_sha256_before_open": _sha(access_log_path),
        "gold_opened": False,
        "score_generated": False,
        "holdout": True,
        "claim_boundary": (
            "This seal proves that all expected page predictions and required artifacts were "
            "fixed before Gold access. It is not an accuracy score or acceptance decision."
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Seal holdout predictions before opening Gold.")
    parser.add_argument("--strategy", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--resource-report", required=True, type=Path)
    parser.add_argument("--access-log", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = seal(args.strategy, args.candidate, args.run_root, args.resource_report, args.access_log, args.output)
    print(json.dumps({
        "output": str(args.output),
        "status": result["status"],
        "pages": result["pages"],
        "represented_pages": result["represented_pages"],
        "artifact_file_count": result["artifact_file_count"],
        "aggregate_sha256": result["artifact_aggregate_sha256"],
        "gold_opened": result["gold_opened"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
