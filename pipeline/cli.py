from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pipeline.export.unified import render_document_outputs
from pipeline.fusion.image_candidates import attach_image_candidate_bundle
from pipeline.fusion.image_caption_candidates import attach_nearby_caption_candidates
from pipeline.normalize.document import normalize_document
from pipeline.platform_preflight import write_preflight
from pipeline.protocol import validate_document
from pipeline.registry import load_adapter, load_registry, validate_registry
from pipeline.util import (
    PROJECT_ROOT,
    RUNTIME_DATA_ROOT,
    read_json,
    sha256_file,
    slugify,
    write_json,
)
from pipeline.validation.report import validate_run


def _configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="strict")


def _run_id(source: Path, framework: str, mode: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{slugify(source.stem)}-{framework}-{mode}-{uuid.uuid4().hex[:8]}"


def command_doctor(args: argparse.Namespace) -> int:
    registry = load_registry()["frameworks"]
    names = [args.framework] if args.framework else list(registry)
    results = []
    for name in names:
        adapter = load_adapter(
            name,
            args.version,
            execution_profile=args.execution_profile,
        )
        results.append(adapter.ensure_local())
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(item["ok"] for item in results) else 1


def command_version(args: argparse.Namespace) -> int:
    adapter = load_adapter(
        args.framework,
        args.version,
        execution_profile=args.execution_profile,
    )
    print(json.dumps(adapter.version_info(), ensure_ascii=False, indent=2))
    return 0


def command_capabilities(args: argparse.Namespace) -> int:
    adapter = load_adapter(
        args.framework,
        args.version,
        execution_profile=args.execution_profile,
    )
    print(json.dumps(adapter.capabilities(), ensure_ascii=False, indent=2))
    return 0


def command_platform_preflight(args: argparse.Namespace) -> int:
    report = write_preflight(
        Path(args.output),
        scratch_root=Path(args.scratch_root) if args.scratch_root else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASSED" else 1


def command_validate_registry(args: argparse.Namespace) -> int:
    errors = validate_registry()
    report = {"status": "PASSED" if not errors else "FAILED", "errors": errors}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def command_convert(args: argparse.Namespace) -> int:
    source = Path(args.input).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    adapter = load_adapter(
        args.framework,
        args.version,
        execution_profile=args.execution_profile,
    )
    mode = args.mode or adapter.manifest["default_mode"]
    run_id = args.run_id or _run_id(source, args.framework, mode)
    output_root = Path(args.output_root).resolve()
    run_dir = output_root / run_id
    if run_dir.exists():
        raise FileExistsError(f"Run directory already exists: {run_dir}")
    for name in ("raw", "assets", "logs", "validation"):
        (run_dir / name).mkdir(parents=True, exist_ok=True)
    write_json(
        run_dir / "run.json",
        {
            "schema_version": "1.0",
            "run_id": run_id,
            "status": "RUNNING",
            "source": str(source),
            "source_sha256": sha256_file(source),
            "framework": args.framework,
            "version": adapter.version,
            "manifest_path": str(adapter.manifest_path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
            "manifest_sha256": sha256_file(adapter.manifest_path),
            "model_integrity": adapter.manifest.get("model_integrity", {}),
            "runtime": adapter.manifest.get("runtime", {}),
            "hardware": adapter.manifest.get("hardware", {}),
            "manifest_status": adapter.manifest.get("status", "unknown"),
            "mode": mode,
            "offline": args.execution_profile == "local",
            "execution_profile": args.execution_profile,
            "network_policy": adapter.network_policy,
            "started_at": datetime.now(UTC).isoformat(),
        },
    )
    try:
        result = adapter.convert(source, run_dir / "raw", mode)
        document = normalize_document(
            source=source,
            framework=args.framework,
            version=adapter.version,
            mode=mode,
            structured_path=result.structured_path,
            markdown_path=result.markdown_path,
            elapsed_seconds=result.elapsed_seconds,
            run_id=run_id,
            raw_root=run_dir / "raw",
        )
        if args.image_candidate_bundle:
            candidate_bundle = Path(args.image_candidate_bundle).resolve()
            if not candidate_bundle.is_file():
                raise FileNotFoundError(candidate_bundle)
            attach_image_candidate_bundle(
                document,
                read_json(candidate_bundle),
            )
        if args.nearby_image_caption_candidates:
            attach_nearby_caption_candidates(document)
        validate_document(document)
        write_json(run_dir / "document.json", document)
        render_document_outputs(document, run_dir, run_dir / "raw")
        report = validate_run(run_dir, source)
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        semantic_review = (
            report.get("semantic_risk_probe", {}).get("status") == "NEEDS_REVIEW"
        )
        run.update(
            {
                "status": (
                    "COMPLETED"
                    if report["summary"]["fail"] == 0 and not semantic_review
                    else "NEEDS_REVIEW"
                ),
                "finished_at": datetime.now(UTC).isoformat(),
                "elapsed_seconds": result.elapsed_seconds,
                "command": result.command,
            }
        )
        write_json(run_dir / "run.json", run)
    except Exception as exc:
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        run.update(
            {
                "status": "FAILED",
                "finished_at": datetime.now(UTC).isoformat(),
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        write_json(run_dir / "run.json", run)
        raise
    print(run_dir)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="falconest-doc")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--framework")
    doctor.add_argument("--version")
    doctor.add_argument(
        "--execution-profile",
        choices=("local", "online"),
        default="local",
        help="Use local cached resources by default; online is explicit.",
    )
    doctor.set_defaults(func=command_doctor)
    for command, function in (
        ("version", command_version),
        ("capabilities", command_capabilities),
    ):
        item = sub.add_parser(command)
        item.add_argument("--framework", required=True)
        item.add_argument("--version")
        item.add_argument(
            "--execution-profile",
            choices=("local", "online"),
            default="local",
        )
        item.set_defaults(func=function)
    convert = sub.add_parser("convert")
    convert.add_argument("--framework", required=True)
    convert.add_argument("--version")
    convert.add_argument("--mode")
    convert.add_argument(
        "--execution-profile",
        choices=("local", "online"),
        default="local",
        help="Default local profile disables remote model/service access.",
    )
    convert.add_argument("--input", required=True)
    convert.add_argument("--output-root", default=str(RUNTIME_DATA_ROOT / "runs"))
    convert.add_argument("--run-id")
    convert.add_argument(
        "--image-candidate-bundle",
        type=Path,
        help=(
            "Optional local candidate bundle. Exact-match outputs are attached "
            "as unselected review evidence; no image semantics are promoted."
        ),
    )
    convert.add_argument(
        "--nearby-image-caption-candidates",
        action="store_true",
        help=(
            "Attach strict same-page nearby figure-caption candidates as "
            "unselected review evidence; no image semantics are promoted."
        ),
    )
    convert.set_defaults(func=command_convert)
    preflight = sub.add_parser("platform-preflight")
    preflight.add_argument("--output", required=True)
    preflight.add_argument("--scratch-root")
    preflight.set_defaults(func=command_platform_preflight)
    registry = sub.add_parser("validate-registry")
    registry.set_defaults(func=command_validate_registry)
    return parser


def main() -> int:
    _configure_utf8_streams()
    try:
        args = build_parser().parse_args()
        return args.func(args)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
