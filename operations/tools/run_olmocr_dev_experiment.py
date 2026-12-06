from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_frozen_policy(
    policy_path: Path,
    manifest_path: Path,
    *,
    framework: str,
    version: str | None,
    mode: str,
) -> dict[str, Any]:
    """Fail closed unless a holdout policy matches every frozen artifact."""
    policy = _read_json(policy_path)
    if policy.get("status") != "FROZEN_BEFORE_HOLDOUT":
        raise RuntimeError("Holdout policy is not frozen before evaluation")
    if policy.get("holdout_opened") is not False:
        raise RuntimeError("Holdout policy does not record an unopened holdout")
    candidate = policy.get("candidate")
    if not isinstance(candidate, dict):
        raise RuntimeError("Holdout policy has no candidate object")
    actual_candidate = {
        "framework": framework,
        "version": version,
        "mode": mode,
    }
    expected_candidate = {
        "framework": candidate.get("framework"),
        "version": candidate.get("version"),
        "mode": candidate.get("mode"),
    }
    if actual_candidate != expected_candidate:
        raise RuntimeError(
            f"Candidate does not match frozen policy: {actual_candidate!r}"
        )
    if _sha256(manifest_path) != str(policy.get("subset_manifest_sha256") or ""):
        raise RuntimeError("Frozen subset manifest hash mismatch")
    artifacts = policy.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise RuntimeError("Holdout policy has no frozen artifact hashes")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise RuntimeError("Invalid frozen artifact entry")
        relative = artifact.get("path")
        expected = artifact.get("sha256")
        if not isinstance(relative, str) or not isinstance(expected, str):
            raise RuntimeError("Incomplete frozen artifact entry")
        target = PROJECT_ROOT / relative
        if not target.is_file():
            raise RuntimeError(f"Frozen artifact is missing: {relative}")
        if _sha256(target) != expected:
            raise RuntimeError(f"Frozen artifact hash mismatch: {relative}")
    return policy


def _profile_id(framework: str, mode: str) -> str:
    return f"{framework}-{mode}".replace("_", "-")


def _run_id(item_id: str, framework: str, mode: str) -> str:
    framework_token = {
        "opendataloader-pdf": "odl",
        "docling": "doc",
        "mineru": "mu",
        "paddleocr-vl": "pvl",
    }.get(framework, framework[:4])
    mode_token = {
        "local-fast": "fast",
        "local-cluster": "cluster",
        "standard-accurate": "accurate",
        "hybrid-high": "hybrid",
        "vlm-engine": "vlm",
        "pipeline-ocr": "ocr",
    }.get(mode, mode[:8])
    item_token = (
        item_id[:10].lower()
        if re.fullmatch(r"[0-9a-fA-F]{10,}", item_id)
        else hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:10]
    )
    return f"ob-{item_token}-{framework_token}-{mode_token}"


def _work_profile_id(framework: str, mode: str) -> str:
    sample = _run_id("0000000000", framework, mode)
    return sample.removeprefix("ob-0000000000-")


def _source_relative_path(item: dict[str, Any]) -> Path:
    value = item.get("local_path") or item.get("pdf_path")
    if not isinstance(value, str) or not value:
        raise ValueError(f"Development item has no PDF path: {item.get('id')}")
    return Path(value)


def _prediction_relative_path(item: dict[str, Any]) -> Path:
    image_path = item.get("image_path")
    if isinstance(image_path, str) and image_path:
        return Path(Path(image_path).name).with_suffix(".md")
    return _source_relative_path(item).with_suffix(".md")


def _category(item: dict[str, Any]) -> str:
    category = item.get("category")
    if isinstance(category, str) and category:
        return category
    page_attribute = item.get("page_attribute")
    if isinstance(page_attribute, dict):
        data_source = page_attribute.get("data_source")
        if isinstance(data_source, str) and data_source:
            return data_source
    return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run one converter profile over every selected PDF in a split. "
            "Conversion failures are recorded and never removed from evaluation."
        )
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("suite_root", type=Path)
    parser.add_argument("--framework", required=True)
    parser.add_argument("--version")
    parser.add_argument("--mode", required=True)
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument(
        "--unlock-frozen-holdout",
        action="store_true",
        help="Required with a valid frozen policy before holdout conversion.",
    )
    parser.add_argument(
        "--frozen-policy",
        type=Path,
        help="Immutable pre-run policy with candidate and artifact hashes.",
    )
    parser.add_argument("--per-document-timeout", type=int, default=1800)
    parser.add_argument(
        "--work-root",
        type=Path,
        help=(
            "Optional short temporary run root for Windows path compatibility. "
            "Reports and collected outputs remain under suite_root."
        ),
    )
    args = parser.parse_args()

    manifest_path = args.manifest.resolve()
    manifest = _read_json(manifest_path)
    frozen_policy: dict[str, Any] | None = None
    frozen_policy_path: Path | None = None
    if args.split == "holdout":
        if not args.unlock_frozen_holdout:
            raise RuntimeError("Frozen holdout conversion is locked")
        if args.frozen_policy is None:
            raise RuntimeError("Frozen holdout conversion requires --frozen-policy")
        frozen_policy_path = args.frozen_policy.resolve()
        frozen_policy = validate_frozen_policy(
            frozen_policy_path,
            manifest_path,
            framework=args.framework,
            version=args.version,
            mode=args.mode,
        )
    elif args.unlock_frozen_holdout or args.frozen_policy is not None:
        raise RuntimeError("Holdout flags are invalid for the development split")
    items = [item for item in manifest["items"] if item["split"] == args.split]
    profile = _profile_id(args.framework, args.mode)
    profile_root = args.suite_root.resolve() / profile
    runs_root = (
        args.work_root.resolve()
        / _work_profile_id(args.framework, args.mode)
        / "runs"
        if args.work_root
        else profile_root / "runs"
    )
    outputs_root = profile_root / "outputs"
    logs_root = profile_root / "logs"
    logs_root.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(UTC).isoformat()
    stale_outputs_archive: str | None = None
    if args.work_root and outputs_root.exists():
        archive = (
            profile_root
            / "stale-outputs"
            / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        )
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(outputs_root), str(archive))
        stale_outputs_archive = str(archive)
    started = time.perf_counter()
    records: list[dict[str, Any]] = []
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(PROJECT_ROOT)

    for index, item in enumerate(items, start=1):
        source_relative = _source_relative_path(item)
        source = args.dataset_root.resolve() / source_relative
        run_id = _run_id(str(item["id"]), args.framework, args.mode)
        run_dir = runs_root / run_id
        run_metadata_path = run_dir / "run.json"
        output_path = outputs_root / _prediction_relative_path(item)
        reused = False
        status = "FAILED"
        exit_code: int | None = None
        error: str | None = None
        elapsed_seconds: float | None = None

        existing = (
            _read_json(run_metadata_path)
            if run_metadata_path.is_file()
            else {}
        )
        if (
            existing.get("status") in {"COMPLETED", "NEEDS_REVIEW"}
            and (run_dir / "document.md").is_file()
        ):
            reused = True
            status = str(existing["status"])
            elapsed_seconds = existing.get("elapsed_seconds")
        elif run_dir.exists():
            status = str(existing.get("status") or "FAILED")
            error = (
                "Existing non-completed run directory retained; remove or "
                "rename it explicitly before retrying this exact item."
            )
        elif not source.is_file():
            error = f"Missing benchmark source: {source}"
        else:
            command = [
                sys.executable,
                "-m",
                "pipeline.cli",
                "convert",
                "--framework",
                args.framework,
                "--mode",
                args.mode,
                "--input",
                str(source),
                "--output-root",
                str(runs_root),
                "--run-id",
                run_id,
            ]
            if args.version:
                command.extend(["--version", args.version])
            item_started = time.perf_counter()
            try:
                completed = subprocess.run(
                    command,
                    cwd=PROJECT_ROOT,
                    env=environment,
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=args.per_document_timeout,
                )
                exit_code = completed.returncode
                (logs_root / f"{run_id}.stdout.log").write_text(
                    completed.stdout,
                    encoding="utf-8",
                )
                (logs_root / f"{run_id}.stderr.log").write_text(
                    completed.stderr,
                    encoding="utf-8",
                )
                run_metadata = (
                    _read_json(run_metadata_path)
                    if run_metadata_path.is_file()
                    else {}
                )
                status = str(
                    run_metadata.get("status")
                    or ("COMPLETED" if completed.returncode == 0 else "FAILED")
                )
                elapsed_seconds = run_metadata.get("elapsed_seconds")
                error = run_metadata.get("error")
                if completed.returncode != 0 and not error:
                    error = completed.stderr[-2000:].strip()
            except subprocess.TimeoutExpired:
                error = (
                    f"Per-document timeout after "
                    f"{args.per_document_timeout} seconds"
                )
            if elapsed_seconds is None:
                elapsed_seconds = time.perf_counter() - item_started

        document_markdown = run_dir / "document.md"
        if (
            status in {"COMPLETED", "NEEDS_REVIEW"}
            and document_markdown.is_file()
        ):
            output_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(document_markdown, output_path)

        record = {
            "index": index,
            "id": item["id"],
            "category": _category(item),
            "source": str(source),
            "run_id": run_id,
            "run_dir": str(run_dir),
            "output": str(output_path),
            "status": status,
            "exit_code": exit_code,
            "elapsed_seconds": elapsed_seconds,
            "reused": reused,
            "error": error,
        }
        records.append(record)
        _write_json(
            profile_root / "experiment.json",
            {
                "schema_version": "1.0",
                "status": "RUNNING",
                "framework": args.framework,
                "version": args.version,
                "mode": args.mode,
                "profile": profile,
                "work_root": str(runs_root),
                "stale_outputs_archive": stale_outputs_archive,
                "split": args.split,
                "frozen_policy": str(frozen_policy_path) if frozen_policy_path else None,
                "frozen_policy_sha256": (
                    _sha256(frozen_policy_path) if frozen_policy_path else None
                ),
                "expected_documents": len(items),
                "completed_documents": sum(
                    record["status"] in {"COMPLETED", "NEEDS_REVIEW"}
                    for record in records
                ),
                "started_at": started_at,
                "updated_at": datetime.now(UTC).isoformat(),
                "records": records,
            },
        )
        print(
            json.dumps(
                {
                    "index": index,
                    "total": len(items),
                    "id": item["id"],
                    "category": _category(item),
                    "status": status,
                    "elapsed_seconds": elapsed_seconds,
                    "reused": reused,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    completed_count = sum(
        record["status"] in {"COMPLETED", "NEEDS_REVIEW"}
        for record in records
    )
    final = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED" if completed_count == len(items) else "PARTIAL_FAILURE"
        ),
        "framework": args.framework,
        "version": args.version,
        "mode": args.mode,
        "profile": profile,
        "work_root": str(runs_root),
        "stale_outputs_archive": stale_outputs_archive,
        "split": args.split,
        "frozen_policy": str(frozen_policy_path) if frozen_policy_path else None,
        "frozen_policy_sha256": (
            _sha256(frozen_policy_path) if frozen_policy_path else None
        ),
        "holdout_policy_id": (
            str(frozen_policy.get("policy_id") or "") if frozen_policy else None
        ),
        "expected_documents": len(items),
        "completed_documents": completed_count,
        "failed_documents": len(items) - completed_count,
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": time.perf_counter() - started,
        "outputs_root": str(outputs_root),
        "records": records,
    }
    _write_json(profile_root / "experiment.json", final)
    print(json.dumps(final, ensure_ascii=False), flush=True)
    raise SystemExit(0 if completed_count == len(items) else 1)


if __name__ == "__main__":
    main()
