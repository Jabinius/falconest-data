import hashlib
import json
from pathlib import Path

import pypdf


ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "benchmarks" / "cases" / "xfund-v1.0-multilingual-forms-dev20"


def test_xfund_case_is_fixed_hash_bound_development_data() -> None:
    manifest = json.loads((CASE / "manifest.json").read_text(encoding="utf-8"))
    source = CASE / "source.pdf"

    assert manifest["status"] == "DEVELOPMENT_CASE_BUILT_NOT_HOLDOUT"
    assert manifest["holdout"] is False
    assert manifest["score_eligible_for_full_richtext"] is False
    assert manifest["selection"]["gold_used_to_select"] is False
    assert manifest["selection"]["pages"] == 20
    assert manifest["selection"]["languages"] == ["de", "fr", "it", "pt"]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == manifest[
        "source_pdf_sha256"
    ]
    assert len(pypdf.PdfReader(str(source)).pages) == 20


def test_xfund_case_has_five_hash_bound_pages_per_language() -> None:
    manifest = json.loads((CASE / "manifest.json").read_text(encoding="utf-8"))

    for language in ("de", "fr", "it", "pt"):
        records = [item for item in manifest["pages"] if item["language"] == language]
        assert len(records) == 5
        for item in records:
            asset = CASE / item["source_asset"]
            assert asset.is_file()
            assert hashlib.sha256(asset.read_bytes()).hexdigest() == item[
                "source_asset_sha256"
            ]
            assert item["annotations"]
