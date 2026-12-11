from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "benchmarks" / "reports" / "pdf-public-sample-gap-direct-ocr-20260807.json"
RAPID_REPORT = ROOT / "benchmarks" / "runs" / "public-sample-gap-rapidocr-v2-20260807" / "run.json"
RAPID_OFFICIAL = ROOT / "benchmarks" / "reports" / "pdf-public-sample-gap-rapidocr-official-20260807.json"


def test_direct_raster_ocr_probe_fails_closed_on_shared_gpu() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8-sig"))

    assert report["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert report["input_modality"] == "direct_raster_image"
    assert report["input_count"] == 23
    assert report["score_eligible"] is False
    assert report["results"] == []
    assert report["gpu_preflight"]["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert report["output_health"]["pages_completed"] == 0
    assert report["output_health"]["replacement_characters"] == 0


def test_rapidocr_cpu_candidate_has_complete_utf8_outputs() -> None:
    run = json.loads(RAPID_REPORT.read_text(encoding="utf-8-sig"))
    official = json.loads(RAPID_OFFICIAL.read_text(encoding="utf-8-sig"))

    assert run["status"] == "COMPLETED_CANDIDATE_ONLY"
    assert run["input_modality"] == "direct_raster_image"
    assert run["output_health"]["pages_completed"] == 23
    assert run["output_health"]["nonempty_pages"] == 23
    assert run["output_health"]["detections"] == 1298
    assert run["output_health"]["replacement_characters"] == 0
    assert run["score_eligible"] is False
    assert official["status"] == "COMPLETED"
    assert official["prediction_inventory"]["present_count"] == 23
    assert official["prediction_inventory"]["invalid_unicode_sentinels"] == []
    assert official["official_summary"]["notebook_metric_summary"]["metrics"][
        "text_block_Edit_dist"
    ]["raw"] < 0.3
