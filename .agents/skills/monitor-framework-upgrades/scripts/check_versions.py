from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SOURCES = {
    "mineru": ("github", "https://api.github.com/repos/opendatalab/MinerU/releases"),
    "docling": ("pypi", "https://pypi.org/pypi/docling/json"),
    "paddleocr-vl": (
        "github",
        "https://api.github.com/repos/PaddlePaddle/PaddleOCR/releases",
    ),
}


def normalized_version(value: str) -> str:
    match = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", value)
    return match.group(1) if match else value.strip().lstrip("v")


def fetch(url: str) -> Any:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/vnd.github+json, application/json",
                    "User-Agent": "falconest-upgrade-monitor/1.0",
                },
            )
            with urllib.request.urlopen(request, timeout=45) as response:
                return json.load(response)
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2**attempt)
    assert last_error is not None
    raise last_error


def latest(kind: str, value: Any, include_prerelease: bool) -> dict[str, Any]:
    if kind == "pypi":
        return {"version": value["info"]["version"], "prerelease": False}
    for release in value:
        if release.get("draft"):
            continue
        if release.get("prerelease") and not include_prerelease:
            continue
        tag = str(release["tag_name"])
        return {
            "version": normalized_version(tag),
            "tag": tag,
            "prerelease": bool(release.get("prerelease")),
            "published_at": release.get("published_at"),
            "url": release.get("html_url"),
            "notes": release.get("body", "")[:4000],
        }
    raise RuntimeError("No eligible release found")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--include-prerelease", action="store_true")
    args = parser.parse_args()
    registry = json.loads(
        (args.project_root / "frameworks" / "registry.json").read_text(encoding="utf-8")
    )
    results = {}
    success_count = 0
    for name, (kind, url) in SOURCES.items():
        local = registry["frameworks"][name]["current"]
        try:
            upstream = latest(kind, fetch(url), args.include_prerelease)
            success_count += 1
            results[name] = {
                "status": "OK",
                "local": local,
                "upstream": upstream,
                "update_available": normalized_version(local)
                != normalized_version(upstream["version"]),
                "source": url,
            }
        except Exception as exc:
            results[name] = {
                "status": "ERROR",
                "local": local,
                "upstream": None,
                "update_available": None,
                "source": url,
                "error": f"{type(exc).__name__}: {exc}",
            }
    report = {
        "schema_version": "1.0",
        "checked_at": datetime.now(UTC).isoformat(),
        "include_prerelease": args.include_prerelease,
        "successful_sources": success_count,
        "frameworks": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(args.output.resolve())
    return 0 if success_count else 2


if __name__ == "__main__":
    raise SystemExit(main())
