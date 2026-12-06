from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/docx-export-visual-wps-20260806.json"
SCRIPT = ROOT / "scripts/render_docx_with_wps.ps1"


def test_wps_visual_report_is_scoped_and_non_scoreable() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    assert report["status"] == "WINDOWS_VISUAL_RENDER_VERIFIED_CROSS_PLATFORM_PENDING"
    assert report["renderer"]["automation"] == "KWPS.Application.ExportAsFixedFormat"
    assert report["renderer"]["pages"] == 1
    assert report["page_render"]["pages_rendered"] == 1
    assert report["page_render"]["visual_inspection"] == "PASS"
    assert report["score_eligible"] is False
    boundary = report["claim_boundary"]
    assert "macOS" in boundary
    assert "semantic accuracy" in boundary


def test_wps_script_is_read_only_and_refuses_overwrite() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "Documents.Open($inputPath, $false, $true)" in source
    assert "Refusing to overwrite an existing PDF" in source
    assert "ExportAsFixedFormat($outputPath, 17, $false)" in source
    assert "input_sha256" in source
    assert "output_sha256" in source
