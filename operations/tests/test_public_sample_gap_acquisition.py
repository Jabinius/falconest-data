from __future__ import annotations

import json
import urllib.parse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks" / "reports" / "pdf-public-sample-gap-acquisition-20260807.json"
ACQUIRED = ROOT / "benchmarks" / "reports" / "pdf-public-sample-gap-acquired-20260807.json"
OUTPUT_AUDIT = ROOT / "benchmarks" / "reports" / "pdf-public-sample-gap-opendataloader-output-audit-20260807.json"


def test_public_gap_queue_is_candidate_only_and_disjoint_from_local_selection() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8-sig"))
    queue = report["public_page_queue"]
    paths = [item["image_path"] for item in queue]

    assert report["status"] == "QUEUE_PLANNED_NO_DOWNLOAD"
    assert report["source"]["full_public_metadata_pages"] == 1651
    assert len(paths) == len(set(paths))
    assert len(queue) == 23
    assert all(item["score_eligible"] is False for item in queue)
    assert all(item["status"] == "DOWNLOAD_AND_WRAP_REQUIRED" for item in queue)
    assert all(item["image_local"] is False for item in queue)
    assert all(
        "/datasets/opendatalab/OmniDocBench/resolve/main/images/"
        in item["download_url"]
        and urllib.parse.unquote(item["download_url"].rsplit("/", 1)[-1])
        == item["image_filename"]
        for item in queue
    )
    assert report["requested_axes"]["mixed_script"]["planned"] == 13
    assert report["requested_axes"]["traditional_chinese"]["planned"] == 5
    assert report["requested_axes"]["math_pages"]["planned"] == 5
    assert report["requested_axes"]["cross_page_tables"]["planned"] == 0
    assert report["synthetic_contract_queue"]["score_eligible"] is False


def test_acquired_gap_pages_have_lossless_embedded_pixel_audits_but_are_not_gold() -> None:
    report = json.loads(ACQUIRED.read_text(encoding="utf-8-sig"))
    records = report["records"]

    assert report["status"] == "WRAPPED_PIXEL_AUDITED"
    assert report["score_eligible"] is False
    assert report["failures"] == []
    assert len(records) == 23
    assert all(
        item["embedded_pixel_audit"]["decoded_pixel_byte_equivalent"] is True
        for item in records
    )


def test_raster_wrapper_output_is_labeled_as_image_only_diagnostic() -> None:
    report = json.loads(OUTPUT_AUDIT.read_text(encoding="utf-8-sig"))

    assert report["input_modality"] == "raster_wrapped_single_page_pdf"
    assert report["expected_pages"] == 23
    assert report["markdown_image_only_pages"] == 23
    assert report["structured_image_only_pages"] == 23
    assert report["markdown_semantic_nonempty_pages"] == 0
    assert report["all_pages_image_only"] is True
    assert report["score_eligible"] is False
