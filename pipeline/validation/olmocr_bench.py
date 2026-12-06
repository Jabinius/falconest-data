from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_UPSTREAM_ROOT = (
    PROJECT_ROOT
    / "pipeline"
    / "frameworks"
    / "olmocr-bench-evaluator"
    / "runtime"
    / "upstream"
)
DEFAULT_CACHE_HOME = (
    PROJECT_ROOT / "pipeline" / "frameworks" / "olmocr-bench-evaluator" / "cache-home"
)
OFFICIAL_COMMIT = "f7cfe4c22098b154c76b6ec950d1c0a464eecf8d"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_chromium_executable() -> Path | None:
    candidates = [
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    return None


def resolve_output_path(outputs_root: Path, item: dict[str, Any]) -> Path:
    source_relative = Path(str(item["local_path"])).with_suffix(".md")
    preferred = outputs_root / source_relative
    if preferred.is_file():
        return preferred
    by_id = outputs_root / f"{item['id']}.md"
    if by_id.is_file():
        return by_id
    return preferred


def _source_hashes(upstream_root: Path) -> dict[str, str]:
    relative_paths = [
        Path("olmocr/bench/tests.py"),
        Path("olmocr/bench/table_parsing.py"),
        Path("olmocr/bench/katex/render.py"),
        Path("olmocr/bench/katex/katex.min.js"),
        Path("olmocr/bench/katex/katex.min.css"),
        Path("olmocr/repeatdetect.py"),
    ]
    return {
        str(relative).replace("\\", "/"): _sha256(upstream_root / relative)
        for relative in relative_paths
    }


def _browser_version(executable: Path | None) -> str | None:
    if executable is None:
        return None
    command = [str(executable), "--version"]
    if os.name == "nt":
        escaped_path = str(executable).replace("'", "''")
        command = [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            (
                f"(Get-Item -LiteralPath '{escaped_path}')."
                "VersionInfo.ProductVersion"
            ),
        ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = completed.stdout.strip()
    return version or None


def load_official_test_loader(
    upstream_root: Path = DEFAULT_UPSTREAM_ROOT,
    *,
    cache_home: Path = DEFAULT_CACHE_HOME,
    browser_executable: Path | None = None,
) -> Callable[[dict[str, Any]], Any]:
    upstream_root = upstream_root.resolve()
    if str(upstream_root) not in sys.path:
        sys.path.insert(0, str(upstream_root))

    if browser_executable is not None:
        from playwright.sync_api import BrowserType

        original_launch = BrowserType.launch

        def launch_with_local_browser(
            browser_type: BrowserType, **kwargs: Any
        ) -> Any:
            kwargs.setdefault("executable_path", str(browser_executable))
            return original_launch(browser_type, **kwargs)

        BrowserType.launch = launch_with_local_browser

    cache_home.mkdir(parents=True, exist_ok=True)
    with patch.object(
        Path,
        "home",
        classmethod(lambda cls: cls(cache_home)),
    ):
        tests_module = importlib.import_module("olmocr.bench.tests")
    return tests_module.load_single_test


def _summarize(
    results: list[dict[str, Any]],
    *,
    expected_pages: int,
    present_pages: int,
    missing_outputs: list[str],
    invalid_utf8_outputs: list[str],
) -> dict[str, Any]:
    def group(field: str) -> dict[str, dict[str, int | float]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for result in results:
            grouped[str(result[field])].append(result)
        return {
            name: {
                "total": len(items),
                "passed": sum(bool(item["passed"]) for item in items),
                "failed": sum(not bool(item["passed"]) for item in items),
                "score": (
                    sum(bool(item["passed"]) for item in items) / len(items)
                    if items
                    else 0.0
                ),
            }
            for name, items in sorted(grouped.items())
        }

    passed = sum(bool(result["passed"]) for result in results)
    verified = [
        result for result in results if result.get("checked") == "verified"
    ]
    verified_passed = sum(bool(result["passed"]) for result in verified)
    return {
        "expected_pages": expected_pages,
        "present_pages": present_pages,
        "missing_page_count": len(missing_outputs),
        "missing_outputs": missing_outputs,
        "invalid_utf8_page_count": len(invalid_utf8_outputs),
        "invalid_utf8_outputs": invalid_utf8_outputs,
        "total_tests": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "score": passed / len(results) if results else 0.0,
        "verified": {
            "total": len(verified),
            "passed": verified_passed,
            "failed": len(verified) - verified_passed,
            "score": verified_passed / len(verified) if verified else 0.0,
        },
        "by_category": group("category"),
        "by_test_type": group("type"),
        "evaluation_error_count": sum(
            bool(result.get("evaluation_error")) for result in results
        ),
    }


def evaluate_subset(
    manifest_path: Path,
    outputs_root: Path,
    *,
    split: str = "dev",
    allow_holdout: bool = False,
    verified_only: bool = False,
    upstream_root: Path = DEFAULT_UPSTREAM_ROOT,
    cache_home: Path = DEFAULT_CACHE_HOME,
    browser_executable: Path | None = None,
    test_loader: Callable[[dict[str, Any]], Any] | None = None,
    conversion_profile: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    if split not in {"dev", "holdout", "all"}:
        raise ValueError(f"Unsupported split: {split}")
    if split in {"holdout", "all"} and not allow_holdout:
        raise RuntimeError(
            "Frozen holdout evaluation is locked. Pass allow_holdout=True only "
            "after the routing and fusion policy has been frozen."
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = [
        item
        for item in manifest["items"]
        if split == "all" or item["split"] == split
    ]
    browser_executable = browser_executable or find_chromium_executable()
    if test_loader is None:
        test_loader = load_official_test_loader(
            upstream_root,
            cache_home=cache_home,
            browser_executable=browser_executable,
        )

    results: list[dict[str, Any]] = []
    missing_outputs: list[str] = []
    invalid_utf8_outputs: list[str] = []
    present_pages = 0
    for item in items:
        output_path = resolve_output_path(outputs_root, item)
        content = ""
        page_error: str | None = None
        if not output_path.is_file():
            page_error = "MISSING_OUTPUT"
            missing_outputs.append(str(item["local_path"]))
        else:
            try:
                content = output_path.read_text(encoding="utf-8", errors="strict")
                present_pages += 1
            except UnicodeDecodeError as error:
                page_error = f"INVALID_UTF8: {error}"
                invalid_utf8_outputs.append(str(item["local_path"]))

        for raw_test in item["tests"]:
            if raw_test.get("checked") == "rejected":
                continue
            if verified_only and raw_test.get("checked") != "verified":
                continue
            passed = False
            explanation = page_error or ""
            evaluation_error = False
            if page_error is None:
                try:
                    official_test = test_loader(raw_test)
                    passed, explanation = official_test.run(content)
                except Exception as error:  # Fail closed; never skip a test.
                    evaluation_error = True
                    explanation = f"{type(error).__name__}: {error}"
            results.append(
                {
                    "id": raw_test["id"],
                    "pdf_id": item["id"],
                    "pdf": item["local_path"],
                    "output": str(output_path),
                    "category": item["category"],
                    "split": item["split"],
                    "type": raw_test["type"],
                    "checked": raw_test.get("checked"),
                    "passed": bool(passed),
                    "explanation": explanation,
                    "evaluation_error": evaluation_error,
                }
            )

    return {
        "schema_version": "1.0",
        "benchmark": {
            "name": manifest["dataset"]["name"],
            "dataset_revision": manifest["dataset"]["revision"],
            "subset_manifest": str(manifest_path),
            "subset_manifest_sha256": _sha256(manifest_path),
            "split": split,
            "verified_only": verified_only,
            "holdout_was_explicitly_unlocked": (
                split in {"holdout", "all"} and allow_holdout
            ),
        },
        "evaluator": {
            "implementation": "official AllenAI olmOCR-bench test classes",
            "upstream_commit": OFFICIAL_COMMIT,
            "upstream_root": str(upstream_root),
            "source_sha256": _source_hashes(upstream_root),
            "browser_executable": (
                str(browser_executable) if browser_executable else None
            ),
            "browser_version": _browser_version(browser_executable),
            "browser_override_note": (
                "Official Playwright/KaTeX logic with the locally installed "
                "Chromium-family executable supplied to BrowserType.launch."
            ),
        },
        "outputs_root": str(outputs_root),
        "conversion_profile": conversion_profile or {},
        "summary": _summarize(
            results,
            expected_pages=len(items),
            present_pages=present_pages,
            missing_outputs=missing_outputs,
            invalid_utf8_outputs=invalid_utf8_outputs,
        ),
        "results": results,
    }
