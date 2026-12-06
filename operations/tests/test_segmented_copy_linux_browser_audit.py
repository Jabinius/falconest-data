from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/segmented-copy-real-browser-resilient-v17-copy-complete-v1-linux-three-engine-v2-20260805.json"
DIGEST = "sha256:baed2032d533817f3dbe6425de795788430ba345e819a1201337009ba17c9d07"


def container_path(value: str) -> Path:
    path = Path(value)
    parts = path.parts
    if parts and parts[0] == "workspace":
        return ROOT.joinpath(*parts[1:])
    return path


def test_linux_three_engine_browser_contract_is_pinned_and_honest() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    assert report["status"] == "PASSED"
    assert report["execution_profile"] == "linux"
    assert report["host_platform"] == "linux-x64"
    assert all(report["gates"].values())
    provenance = report["runtime_provenance"]
    assert provenance == {
        "playwright_version": "1.62.0",
        "container_image": "mcr.microsoft.com/playwright:v1.62.0-noble",
        "container_digest": DIGEST,
        "network_mode": "none",
    }

    artifact = container_path(report["input"])
    script = container_path(report["audit_script"])
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == report["input_sha256"]
    assert hashlib.sha256(script.read_bytes()).hexdigest() == report["audit_script_sha256"]

    browsers = {item["engine"]: item for item in report["browsers"]}
    assert set(browsers) == {"chromium", "firefox", "webkit"}
    for browser in browsers.values():
        assert browser["structure"]["blocks"] == 1874
        assert browser["structure"]["buttons"] == 1874
        assert browser["structure"]["renderedKatex"] == 380
        assert browser["structure"]["formulaBlocks"] == 382
        assert browser["structure"]["formulaVisualFallbacks"] == 2
        assert browser["structure"]["reviewOnlyCopyBlocks"] == 2
        assert browser["structure"]["formulaPresentationGaps"] == []
        assert browser["actualBrowserClipboard"]["exactPlainMatch"] is True
        assert browser["externalHttpRequests"] == []
        assert browser["pageErrors"] == []
        assert browser["consoleErrors"] == []

    assert browsers["chromium"]["actualBrowserClipboard"]["richHtmlSupported"] is True
    assert browsers["chromium"]["actualBrowserClipboard"]["exactHtmlMatch"] is True
    for engine in ("firefox", "webkit"):
        assert browsers[engine]["actualBrowserClipboard"]["richHtmlSupported"] is False
        assert browsers[engine]["actualBrowserClipboard"]["exactHtmlMatch"] is None

    assert "pinned Linux container" in report["claim_boundary"]
    assert "does not prove" in report["claim_boundary"]
    assert "macOS" in report["claim_boundary"]
