from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INCLUDE = (
    "pipeline/**/*.py",
    "pipeline/frameworks/registry.json",
    "operations/tools/run_resource_profiled_pdf_conversion.py",
    "operations/tools/convert.ps1",
    "operations/tools/common.ps1",
    "pyproject.toml",
)


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _parse_component(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise ValueError(f"Runtime component must be NAME=VALUE: {value}")
    name, component_value = value.split("=", 1)
    name = name.strip()
    component_value = component_value.strip()
    if not name or not component_value:
        raise ValueError(f"Runtime component must be NAME=VALUE: {value}")
    blocked = {"password", "secret", "token", "access_key", "credential"}
    if any(fragment in name.casefold() for fragment in blocked):
        raise ValueError(f"Secret-like runtime component names are prohibited: {name}")
    return name, component_value


def freeze(
    strategy_path: Path,
    output_path: Path,
    framework: str,
    version: str,
    mode: str,
    runtime_components: list[str],
    include: tuple[str, ...] = DEFAULT_INCLUDE,
) -> dict[str, Any]:
    strategy_path = strategy_path.resolve()
    output_path = output_path.resolve()
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite candidate freeze: {output_path}")
    strategy = json.loads(strategy_path.read_text(encoding="utf-8", errors="strict"))
    if strategy.get("status") != "FROZEN_AWAITING_PREDICTIONS" or strategy.get("gold_opened") is not False:
        raise ValueError("Holdout strategy must be frozen and Gold must remain unopened")

    patterns = list(include)
    if include == DEFAULT_INCLUDE:
        patterns.append(f"pipeline/frameworks/{framework}/versions/{version}/manifest.json")
    paths: set[Path] = set()
    for pattern in patterns:
        matches = [path for path in ROOT.glob(pattern) if path.is_file()]
        if not matches:
            raise FileNotFoundError(f"Candidate include pattern matched no files: {pattern}")
        paths.update(matches)
    files = [
        {
            "path": _relative(path),
            "bytes": path.stat().st_size,
            "sha256": _sha(path),
        }
        for path in sorted(paths, key=lambda value: _relative(value))
    ]
    aggregate = hashlib.sha256()
    for item in files:
        aggregate.update(item["path"].encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(item["sha256"].encode("ascii"))
        aggregate.update(b"\n")
    components = dict(_parse_component(value) for value in runtime_components)
    result = {
        "schema_version": "falconest-holdout-candidate-freeze-1.0",
        "status": "CANDIDATE_FROZEN_AWAITING_PREDICTIONS",
        "created_at": datetime.now(UTC).isoformat(),
        "strategy": _relative(strategy_path),
        "strategy_sha256": _sha(strategy_path),
        "candidate": {
            "framework": framework,
            "version": version,
            "mode": mode,
            "implementation_file_count": len(files),
            "implementation_aggregate_sha256": aggregate.hexdigest(),
            "files": files,
            "runtime_components": components,
        },
        "gold_opened": False,
        "predictions_generated": False,
        "policy_locked": True,
        "excluded_from_hashing": [
            "worker credentials and remote-service configuration",
            "benchmark Gold payloads",
            "previous predictions and reports",
            "unrelated web-admin and admin API code",
        ],
        "claim_boundary": (
            "This seal binds the candidate implementation, declared runtime components, and "
            "holdout strategy before prediction. It is not a quality result, and secrets are "
            "intentionally excluded because they do not affect local document inference."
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
    parser = argparse.ArgumentParser(description="Freeze a PDF candidate before holdout prediction.")
    parser.add_argument("--strategy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--framework", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--runtime-component", action="append", default=[])
    args = parser.parse_args()
    result = freeze(
        args.strategy,
        args.output,
        args.framework,
        args.version,
        args.mode,
        args.runtime_component,
    )
    print(json.dumps({
        "output": str(args.output),
        "status": result["status"],
        "files": result["candidate"]["implementation_file_count"],
        "aggregate_sha256": result["candidate"]["implementation_aggregate_sha256"],
        "gold_opened": result["gold_opened"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
