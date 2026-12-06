from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = (
    ROOT / "benchmarks/reports/platform-compatibility-matrix-v3-20260805.json"
)


def test_platform_matrix_is_evidence_bound_and_does_not_claim_macos() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    assert report["status"] == "PARTIAL_MACOS_NOT_RUN"
    windows = report["platforms"]["windows"]
    linux = report["platforms"]["linux"]
    macos = report["platforms"]["macos"]
    assert windows["core_preflight"] == "PASSED"
    assert windows["core_required_gates"]["required_passed"] == 7
    assert windows["real_100_page_conversion"]["pages"] == 100
    assert windows["real_100_page_conversion"]["within_1800_seconds"] is True
    assert windows["real_100_page_conversion"]["semantic_accuracy_proved"] is False
    windows_odl = windows["portable_cpu_100_page_conversion"]
    assert windows_odl["status"] == "NEEDS_REVIEW"
    assert windows_odl["pages"] == 100
    assert windows_odl["represented_pages"] == 100
    assert windows_odl["within_1800_seconds"] is True
    assert windows_odl["quality_passed"] is False
    assert linux["core_preflight"] == "PASSED"
    assert linux["core_required_gates"]["required_passed"] == 7
    assert linux["execution"]["network_mode"] == "none"
    assert linux["execution"]["workspace_mount"] == "read-only"
    linux_actual100 = linux["real_100_page_conversion"]
    assert linux_actual100["status"] == "NEEDS_REVIEW"
    assert linux_actual100["pages"] == 100
    assert linux_actual100["represented_pages"] == 100
    assert linux_actual100["extracted_images"] == 387
    assert linux_actual100["image_descriptions"] == 0
    assert linux_actual100["raw_undecodable_glyph_sentinels"] == 368
    assert linux_actual100["replacement_characters"] == 0
    assert linux_actual100["windows_linux_output_equivalent"] is True
    assert linux_actual100["within_1800_seconds"] is True
    assert linux_actual100["quality_passed"] is False
    assert linux_actual100["semantic_accuracy_proved"] is False
    native_fallback = linux[
        "deterministic_native_fallback_100_page_conversion"
    ]
    assert native_fallback["facsimile_pages"] == 100
    assert native_fallback["within_1800_seconds"] is True
    assert set(linux["segmented_copy"]["engines"]) == {
        "chromium",
        "firefox",
        "webkit",
    }
    windows_copy = windows["segmented_copy"]
    linux_copy = linux["segmented_copy"]
    assert windows_copy["input_sha256"] == linux_copy["input_sha256"]
    assert windows_copy["input_path_contains_oracle_marker"] is False
    assert linux_copy["input_path_contains_oracle_marker"] is False
    assert windows_copy["blocks"] == 1874
    assert windows_copy["formula_blocks"] == 382
    assert windows_copy["rendered_katex"] == 380
    assert windows_copy["formula_visual_fallbacks"] == 2
    assert windows_copy["review_only_copy_blocks"] == 2
    assert windows_copy["replacement_characters"] == 0
    assert linux_copy["network_mode"] == "none"
    assert all(windows_copy["gates"].values())
    assert all(linux_copy["gates"].values())
    assert macos["core_preflight"] == "NOT_RUN"
    assert macos["segmented_copy"] == "NOT_RUN"
    assert "physical macOS" in " ".join(report["not_verified"])
    assert "failed semantic quality gates" in report["claim_boundary"]

    for evidence in report["evidence"].values():
        path = ROOT / evidence["path"]
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == evidence["sha256"]
