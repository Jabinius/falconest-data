from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from pypdf import PdfReader

from pipeline.poppler import prefer_native_pdftoppm


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json"
def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_degradation_matrix_is_frozen_lineage_bound_and_not_sample_inflation() -> None:
    value = json.loads(MANIFEST.read_text(encoding="utf-8", errors="strict"))
    assert value["status"] == "FROZEN_SHARED_GPU_QUALITY_EVALUATED_CLEAN_TIMING_PENDING"
    assert value["holdout"] is False
    assert value["summary"]["independent_source_pages"] == 7
    assert value["summary"]["derived_pages"] == 42
    assert value["summary"]["effective_independent_semantic_pages"] == 7
    assert value["scoring_contract"]["count_derived_pages_as_independent_semantic_pages"] is False
    assert value["scoring_contract"]["score_object_axes_on_rasterized_pages"] is False
    assert value["scoring_contract"]["all_pages_remain_in_scope"] is True
    assert value["scoring_contract"]["failed_pages_receive_zero_not_removal"] is True
    assert value["evaluation"]["status"] == "CPU_AND_SHARED_GPU_QUALITY_COMPLETED_CLEAN_GPU_TIMING_PENDING"
    assert len(value["evaluation"]["methods"]) == 3
    assert value["evaluation"]["primary_metric"] == "semantic_core_fact_check_rate"
    assert len(value["transforms"]) == 6
    assert len(value["page_lineage"]) == 42
    assert [item["output_page"] for item in value["page_lineage"]] == list(range(1, 43))
    occurrences = Counter(
        (item["source_document_id"], item["source_page"])
        for item in value["page_lineage"]
    )
    assert set(occurrences.values()) == {6}
    hashes_by_source = defaultdict(set)
    for item in value["page_lineage"]:
        hashes_by_source[(item["source_document_id"], item["source_page"])].add(
            item["transformed_raster_sha256"]
        )
        assert item["gold_lineage"].endswith("not-an-independent-semantic-sample")
        assert item["non_inherited_object_axes"] == [
            "link_target",
            "form_interactivity",
            "selectable_span",
            "font_style_object",
        ]
    assert all(len(hashes) == 6 for hashes in hashes_by_source.values())
    output_pdf = ROOT / value["output_pdf"]
    assert _sha(output_pdf) == value["output_pdf_sha256"]
    reader = PdfReader(output_pdf)
    assert len(reader.pages) == 42
    assert all(not (page.extract_text() or "").strip() for page in reader.pages)
    assert "\ufffd" not in MANIFEST.read_text(encoding="utf-8")


def test_poppler_shim_prefers_bundled_native_executable(tmp_path: Path) -> None:
    dependencies = tmp_path / "dependencies"
    shim = dependencies / "bin/override/pdftoppm.cmd"
    native = dependencies / "native/poppler/Library/bin/pdftoppm.exe"
    shim.parent.mkdir(parents=True)
    native.parent.mkdir(parents=True)
    shim.touch()
    native.touch()
    assert prefer_native_pdftoppm(shim) == native


def test_poppler_shim_is_retained_without_bundled_executable(tmp_path: Path) -> None:
    shim = tmp_path / "dependencies/bin/override/pdftoppm.cmd"
    shim.parent.mkdir(parents=True)
    shim.touch()
    assert prefer_native_pdftoppm(shim) == shim
