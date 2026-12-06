from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = (
    ROOT
    / "benchmarks/reports/opendataloader-cross-platform-actual100-v1-20260805.json"
)


def test_opendataloader_actual100_is_equivalent_but_not_promoted() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    assert report["status"] == "COMPLETED_NEEDS_REVIEW"
    assert report["source"]["pages"] == 100
    assert report["source"]["development_sample"] is True
    assert report["source"]["holdout"] is False
    assert report["coverage"]["represented_pages"] == 100
    assert report["coverage"]["blocks"] == 2240
    assert report["coverage"]["images"] == 387
    assert report["coverage"]["image_descriptions"] == 0
    assert report["coverage"]["blocks_with_confidence"] == 0
    for execution in report["executions"].values():
        assert execution["within_1800_seconds"] is True
        assert execution["status"] == "NEEDS_REVIEW"

    comparison = report["cross_platform_comparison"]
    assert comparison["equivalent"] is True
    assert all(comparison["raw_formats_equal"].values())
    assert all(comparison["final_render_formats_equal"].values())
    assert all(comparison["canonical_document_sections_equal"].values())
    assert comparison["images"]["byte_identical"] is True
    assert comparison["images"]["windows_count"] == 387
    assert comparison["images"]["linux_count"] == 387

    glyphs = report["undecodable_glyphs"]
    assert glyphs["raw_sentinel"] == "ASCII SUB (U+001A)"
    assert glyphs["raw_sentinel_count"] == 368
    assert glyphs["final_u_fffd_count"] == {"windows": 0, "linux": 0}
    assert glyphs["automatic_character_inference_performed"] is False
    assert glyphs["requires_review_preserved"] is True

    validation = report["validation"]
    assert validation["windows_summary"] == {"pass": 19, "warn": 2, "fail": 1}
    assert validation["linux_summary"] == validation["windows_summary"]
    assert validation["semantic_critical"] == 5
    assert validation["quality_passed"] is False
    assert report["promotion"] == {
        "promoted": False,
        "holdout": False,
        "semantic_accuracy_proved": False,
        "cross_platform_runtime_and_output_contract_proved": True,
    }


def test_opendataloader_actual100_runtime_provenance_hashes_match() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    provenance = report["runtime_provenance"]
    for key in ("manifest", "jar", "linux_jre_archive"):
        item = provenance[key]
        path = ROOT / item["path"]
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
    assert provenance["linux_jre_archive"]["hash_matches"] is True
