from __future__ import annotations

from fastapi.testclient import TestClient

import operations.admin_api.app as admin
from pipeline.capabilities import (
    make_profile_id,
    registry_profiles,
    split_profile_id,
    worker_profiles,
)


def test_profile_id_round_trip_handles_hyphenated_names() -> None:
    profile_id = make_profile_id("paddleocr-vl", "3.7.0", "paddle-vl-vllm")
    assert profile_id == "paddleocr-vl-3.7.0-paddle-vl-vllm"
    assert split_profile_id(profile_id) == (
        "paddleocr-vl",
        "3.7.0",
        "paddle-vl-vllm",
    )


def test_registry_profiles_are_manifest_backed_and_protocol_locked() -> None:
    profiles = registry_profiles()
    ids = {item["profile_id"] for item in profiles}
    assert "mineru-3.4.4-hybrid-high" in ids
    assert "docling-2.114.0-standard-accurate" in ids
    assert "paddleocr-vl-3.7.0-paddle-vl-vllm" in ids
    assert all(item["output_protocol_versions"] == ["3.0.1"] for item in profiles)
    assert all(item["options_schema"]["additionalProperties"] is False for item in profiles)


def test_worker_profile_projection_runs_local_doctor_once_per_version() -> None:
    profiles = worker_profiles(
        [
            "mineru-3.4.4-hybrid-high",
            "mineru-3.4.4-pipeline-ocr",
        ]
    )
    assert set(profiles) == {
        "mineru-3.4.4-hybrid-high",
        "mineru-3.4.4-pipeline-ocr",
    }
    assert all(profiles[item]["ready"] for item in profiles)
    assert all(profiles[item]["model_integrity_ok"] for item in profiles)


def test_document_processing_profile_endpoint_is_filterable() -> None:
    client = TestClient(admin.app)
    response = client.get("/api/document-processing/profiles?input_type=pdf")
    assert response.status_code == 200
    payload = response.json()
    assert payload["output_protocol_version"] == "3.0.1"
    assert payload["default_profile_id"]
    assert payload["items"]
    assert all("pdf" in item["input_types"] for item in payload["items"])

