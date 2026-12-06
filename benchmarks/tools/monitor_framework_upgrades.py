"""Offline-first framework upgrade monitor.

The monitor only discovers upstream releases when ``--online`` is explicit.
It never changes a registry ``current`` pointer.  A candidate plan records the
baseline manifest/model hashes so a later benchmark can compare the exact same
inputs and resource budget.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SOURCES = {
    "mineru": ("github", "https://api.github.com/repos/opendatalab/MinerU/releases"),
    "docling": ("pypi", "https://pypi.org/pypi/docling/json"),
    "paddleocr-vl": ("github", "https://api.github.com/repos/PaddlePaddle/PaddleOCR/releases"),
}


def _version(value: str) -> str:
    match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", value)
    return match.group(1) if match else value.strip().lstrip("v")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _fetch(url: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json, application/json",
            "User-Agent": "falconest-framework-upgrade-monitor/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.load(response)


def _latest(kind: str, payload: Any, include_prerelease: bool) -> dict[str, Any]:
    if kind == "pypi":
        return {"version": str(payload["info"]["version"]), "prerelease": False}
    for release in payload:
        if release.get("draft") or (release.get("prerelease") and not include_prerelease):
            continue
        return {
            "version": _version(str(release["tag_name"])),
            "tag": release.get("tag_name"),
            "prerelease": bool(release.get("prerelease")),
            "published_at": release.get("published_at"),
            "url": release.get("html_url"),
        }
    raise RuntimeError("no eligible release")


def _registry(root: Path) -> dict[str, Any]:
    path = root / "pipeline" / "frameworks" / "registry.json"
    return json.loads(path.read_text(encoding="utf-8"))


def check(root: Path, *, online: bool, include_prerelease: bool) -> dict[str, Any]:
    registry = _registry(root)
    result: dict[str, Any] = {
        "schema_version": "falconest-framework-upgrade-check-1.0",
        "checked_at": datetime.now(UTC).isoformat(),
        "execution_profile": "online" if online else "local",
        "network_policy": "allowed" if online else "none",
        "frameworks": {},
    }
    for name, (kind, url) in SOURCES.items():
        local = str(registry["frameworks"][name]["current"])
        entry: dict[str, Any] = {"local": local, "source": url, "update_available": None}
        if not online:
            entry.update({"status": "NOT_QUERIED_OFFLINE", "upstream": None})
        else:
            try:
                upstream = _latest(kind, _fetch(url), include_prerelease)
                entry.update(
                    {
                        "status": "OK",
                        "upstream": upstream,
                        "update_available": _version(local) != _version(upstream["version"]),
                    }
                )
            except Exception as exc:  # network/API failures are evidence, not success
                entry.update({"status": "ERROR", "upstream": None, "error": f"{type(exc).__name__}: {exc}"})
        result["frameworks"][name] = entry
    return result


def candidate_plan(root: Path, framework: str, version: str, output: Path) -> dict[str, Any]:
    registry = _registry(root)
    item = registry["frameworks"].get(framework)
    if not item:
        raise KeyError(framework)
    current = str(item["current"])
    manifest_entry = item.get("versions", {}).get(current, {})
    manifest_value = manifest_entry.get("manifest")
    manifest_path = root / str(manifest_value) if manifest_value else None
    plan = {
        "schema_version": "falconest-framework-upgrade-candidate-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "framework": framework,
        "baseline_version": current,
        "candidate_version": version,
        "baseline_manifest": manifest_value,
        "baseline_manifest_sha256": _sha256(manifest_path) if manifest_path and manifest_path.is_file() else None,
        "registry_current_unchanged": True,
        "isolation": "candidate environment and model cache only; no stable pointer mutation",
        "promotion_gate": [
            "same input hashes and modes",
            "official evaluator and frozen holdout have no blocking regression",
            "local dependency/model integrity passes",
            "resource budget is acceptable",
            "manual review is complete for unresolved formula/table/image cases",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor framework revisions without auto-promotion")
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--online", action="store_true", help="Explicitly query official GitHub/PyPI sources")
    parser.add_argument("--include-prerelease", action="store_true")
    parser.add_argument("--candidate-framework")
    parser.add_argument("--candidate-version")
    args = parser.parse_args()
    if bool(args.candidate_framework) != bool(args.candidate_version):
        parser.error("--candidate-framework and --candidate-version must be provided together")
    report = (
        candidate_plan(args.project_root.resolve(), args.candidate_framework, args.candidate_version, args.output.resolve())
        if args.candidate_framework
        else check(args.project_root.resolve(), online=args.online, include_prerelease=args.include_prerelease)
    )
    if not args.candidate_framework:
        args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
        args.output.resolve().write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
