from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _case(root: Path, case_id: str) -> dict[str, Any]:
    case_dir = root / "benchmarks" / "cases" / case_id
    manifest_path = case_dir / "manifest.yaml"
    value = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid benchmark manifest: {manifest_path}")
    source = (case_dir / str(value["source"])).resolve()
    gold_config = value.get("gold")
    gold_path = None
    if isinstance(gold_config, dict):
        annotation = gold_config.get("annotations")
        if isinstance(annotation, str) and annotation:
            gold_path = (case_dir / annotation).resolve()
    return {
        "case_id": case_id,
        "manifest": manifest_path,
        "source": source,
        "gold": gold_path,
    }


def _frameworks(root: Path, requested: list[str]) -> list[dict[str, str]]:
    registry = _load_json(root / "pipeline" / "frameworks" / "registry.json")["frameworks"]
    names = requested or list(registry)
    result = []
    for name in names:
        value = registry[name]
        version = str(value["current"])
        manifest = _load_json(root / value["versions"][version]["manifest"])
        result.append(
            {
                "name": name,
                "version": version,
                "mode": str(manifest["default_mode"]),
            }
        )
    return result


def _mode_overrides(values: list[str]) -> dict[str, str]:
    result = {}
    for value in values:
        framework, separator, mode = value.partition("=")
        if not separator or not framework or not mode:
            raise ValueError(f"Invalid --mode override: {value}")
        result[framework] = mode
    return result


def _profiles(root: Path, values: list[str]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for value in values:
        framework, separator, mode = value.partition("=")
        if not separator or not framework or not mode:
            raise ValueError(f"Invalid --profile: {value}")
        profile = _frameworks(root, [framework])[0]
        profile["mode"] = mode
        result.append(profile)
    return result


def build_plan(args: argparse.Namespace) -> dict[str, Any]:
    root = args.project_root.resolve()
    requested_cases = args.cases or [
        "mixed-content-born-digital",
        "mixed-content-scanned",
        "mixed-content-degraded",
    ]
    cases = [_case(root, case_id) for case_id in requested_cases]
    frameworks = (
        _profiles(root, args.profile)
        if args.profile
        else _frameworks(root, args.frameworks)
    )
    if not args.profile:
        overrides = _mode_overrides(args.mode)
        for framework in frameworks:
            framework["mode"] = overrides.get(
                framework["name"], framework["mode"]
            )
    output_root = (
        args.output_root.resolve()
        if args.output_root
        else root
        / "benchmarks"
        / "runs"
        / ("matrix-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
    )
    return {
        "project_root": root,
        "output_root": output_root,
        "cases": cases,
        "frameworks": frameworks,
    }


def execute(plan: dict[str, Any]) -> dict[str, Any]:
    root: Path = plan["project_root"]
    output_root: Path = plan["output_root"]
    output_root.mkdir(parents=True, exist_ok=False)
    results = []
    for case in plan["cases"]:
        successful: list[Path] = []
        case_results = []
        for framework in plan["frameworks"]:
            run_id = (
                f"{case['case_id']}-{framework['name']}-"
                f"{framework['mode']}"
            ).replace("/", "-")
            command = [
                sys.executable,
                "-m",
                "pipeline.cli",
                "convert",
                "--framework",
                framework["name"],
                "--version",
                framework["version"],
                "--mode",
                framework["mode"],
                "--input",
                str(case["source"]),
                "--output-root",
                str(output_root),
                "--run-id",
                run_id,
            ]
            completed = subprocess.run(
                command,
                cwd=root,
                text=True,
                capture_output=True,
                check=False,
            )
            run_dir = output_root / run_id
            if completed.returncode == 0:
                successful.append(run_dir)
            case_results.append(
                {
                    **framework,
                    "run_id": run_id,
                    "returncode": completed.returncode,
                    "stdout": completed.stdout[-4000:],
                    "stderr": completed.stderr[-4000:],
                }
            )
        report_dir = output_root / "reports" / case["case_id"]
        if successful:
            command = [
                sys.executable,
                "-m",
                "pipeline.validation.compare",
                *(str(path) for path in successful),
                "--report-dir",
                str(report_dir),
            ]
            if case["gold"]:
                command.extend(["--gold", str(case["gold"])])
            subprocess.run(command, cwd=root, check=True)
        results.append(
            {
                "case_id": case["case_id"],
                "source": str(case["source"]),
                "gold": str(case["gold"]) if case["gold"] else None,
                "runs": case_results,
                "report": str(report_dir) if successful else None,
            }
        )
    summary = {
        "schema_version": "1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "output_root": str(output_root),
        "results": results,
    }
    (output_root / "matrix-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def _serializable_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_root": str(plan["project_root"]),
        "output_root": str(plan["output_root"]),
        "cases": [
            {
                **item,
                "manifest": str(item["manifest"]),
                "source": str(item["source"]),
                "gold": str(item["gold"]) if item["gold"] else None,
            }
            for item in plan["cases"]
        ],
        "frameworks": plan["frameworks"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--cases", nargs="*", default=[])
    parser.add_argument("--frameworks", nargs="*", default=[])
    parser.add_argument(
        "--mode",
        action="append",
        default=[],
        help="Override a mode using framework=mode.",
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=[],
        help=(
            "Add a framework=mode profile. Repeat to compare multiple modes "
            "from the same framework."
        ),
    )
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    plan = build_plan(args)
    if not args.execute:
        print(json.dumps(_serializable_plan(plan), ensure_ascii=False, indent=2))
        return 0
    summary = execute(plan)
    print(summary["output_root"])
    return (
        1
        if any(
            run["returncode"]
            for result in summary["results"]
            for run in result["runs"]
        )
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
