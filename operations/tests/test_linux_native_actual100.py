from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks/reports/linux-native-pdf-object-actual100-v1-20260804.json"


def test_linux_actual100_is_complete_but_not_misreported_as_quality_pass() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8", errors="strict"))
    assert report["status"] == "COMPLETED_NEEDS_REVIEW"
    assert report["execution"]["platform"] == "linux-x86_64-container"
    assert report["execution"]["network_mode"] == "none"
    assert report["execution"]["workspace_mount"] == "read-only"
    assert report["execution"]["within_1800_seconds"] is True
    assert report["execution"]["end_to_end_seconds"] < 60
    assert report["execution"]["central_archive"]["status"] == (
        "SKIPPED_UNWRITABLE_DEFAULT"
    )
    assert report["coverage"] == {
        "source_pages": 100,
        "represented_pages": 100,
        "blocks": 100,
        "facsimile_pages": 100,
        "formats": ["json", "markdown", "html", "text"],
        "replacement_characters": 0,
    }
    assert report["validation"]["summary"] == {"pass": 20, "warn": 1, "fail": 1}
    assert report["validation"]["semantic_critical"] == 3
    assert report["validation"]["quality_passed"] is False
    assert report["promotion"] == {
        "promoted": False,
        "holdout": False,
        "semantic_accuracy_proved": False,
    }
    assert report["preserved_failed_attempt"]["status"] == "FAILED"
    assert "Read-only file system" in report["preserved_failed_attempt"]["error"]
    assert "not a quality pass" in report["claim_boundary"]

    run = ROOT / report["execution"]["source_run"]
    for name, artifact in report["artifacts"].items():
        path = run / name
        assert path.is_file()
        assert path.stat().st_size == artifact["bytes"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact["sha256"]
