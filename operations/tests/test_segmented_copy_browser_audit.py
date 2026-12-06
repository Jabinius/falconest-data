from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/segmented-copy-real-browser-resilient-v17-copy-complete-v1-windows-v2-20260805.json"


def test_real_browser_segmented_copy_report_is_integral_and_strictly_bounded() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    assert report["status"] == "PASSED"
    assert report["audit"] == "SEGMENTED_COPY_REAL_BROWSER_CONTRACT"
    assert report["host_platform"] == "win32-x64"
    assert report["runtime_provenance"]["playwright_version"] == "1.62.0"
    script = ROOT / report["audit_script"]
    assert hashlib.sha256(script.read_bytes()).hexdigest() == report["audit_script_sha256"]
    assert len(report["browsers"]) == 2
    assert all(report["gates"].values())
    assert report["gates"]["actual_browser_clipboard_plain_and_html_exact"] is True
    assert report["gates"]["every_formula_block_has_katex_or_source_fallback"] is True

    artifact = ROOT / report["input"]
    assert artifact.is_file()
    assert artifact.stat().st_size == report["input_bytes"]
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == report["input_sha256"]

    for browser in report["browsers"]:
        assert browser["status"] == "PASSED"
        assert browser["structure"]["blocks"] == 1874
        assert browser["structure"]["buttons"] == 1874
        assert browser["structure"]["formulaBlocks"] == 382
        assert browser["structure"]["renderedKatex"] == 380
        assert browser["structure"]["formulaVisualFallbacks"] == 2
        assert browser["structure"]["reviewOnlyCopyBlocks"] == 2
        assert browser["structure"]["formulaPresentationGaps"] == []
        assert browser["actualBrowserClipboard"]["types"] == ["text/html", "text/plain"]
        assert browser["actualBrowserClipboard"]["exactPlainMatch"] is True
        assert browser["actualBrowserClipboard"]["exactHtmlMatch"] is True
        assert browser["fallbackPlainCopy"]["exactMatch"] is True
        assert browser["externalHttpRequests"] == []
        assert browser["pageErrors"] == []
        assert browser["consoleErrors"] == []

    boundary = report["claim_boundary"]
    assert "one Windows host" in boundary
    assert "does not prove" in boundary
    assert "macOS/Linux" in boundary
