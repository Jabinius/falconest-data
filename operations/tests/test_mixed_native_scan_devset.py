from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[2]
CASE = ROOT / "benchmarks" / "cases" / "mixed-native-scan-dev20"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_mixed_case_is_hash_bound_and_alternating() -> None:
    manifest = json.loads((CASE / "manifest.json").read_text(encoding="utf-8"))
    source = CASE / "source.pdf"
    assert manifest["holdout"] is False
    assert manifest["full_richtext_score_eligible"] is False
    assert manifest["source_pdf_sha256"] == _sha(source)
    assert len(PdfReader(str(source)).pages) == 20
    assert [item["kind"] for item in manifest["pages"]] == [
        kind for _ in range(10) for kind in ("native", "scan")
    ]
    assert all(
        item.get("native_text") and len(item["native_text"].strip()) > 20
        for item in manifest["pages"]
        if item["kind"] == "native"
    )
    assert all(
        item.get("annotations")
        for item in manifest["pages"]
        if item["kind"] == "scan"
    )
