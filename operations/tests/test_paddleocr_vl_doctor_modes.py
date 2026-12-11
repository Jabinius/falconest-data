from __future__ import annotations

import subprocess
from pathlib import Path

from pipeline.adapters.paddleocr_vl import PaddleOCRVLAdapter


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "frameworks" / "paddleocr-vl" / "versions" / "3.7.0" / "manifest.json"


def test_vllm_doctor_checks_service_image_and_running_container(
    monkeypatch,
) -> None:
    adapter = PaddleOCRVLAdapter(version="3.7.0", manifest_path=MANIFEST)
    monkeypatch.setattr(
        PaddleOCRVLAdapter,
        "command_exists",
        staticmethod(lambda command: command == "docker"),
    )

    def fake_run(command, **kwargs):
        if command[:3] == ["docker", "info", "--format"]:
            return subprocess.CompletedProcess(command, 0, '"27.0.0"', "")
        if command[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(command, 0, '"sha256:vllm"', "")
        if command[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(command, 0, "true", "")
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", fake_run)
    health = adapter.doctor(mode="paddle-vl-vllm")

    assert health["ok"] is True
    assert health["mode"] == "paddle-vl-vllm"
    assert health["service_image"].startswith("falconest/paddleocr-vllm:0.12.0-candidate@")
    assert health["service_container"] == "paddle-vllm"
    assert health["service_running"] is True


def test_native_doctor_keeps_versioned_runtime_image_contract(monkeypatch) -> None:
    adapter = PaddleOCRVLAdapter(version="3.7.0", manifest_path=MANIFEST)
    monkeypatch.setattr(
        PaddleOCRVLAdapter,
        "command_exists",
        staticmethod(lambda command: command == "docker"),
    )

    def fake_run(command, **kwargs):
        if command[:3] == ["docker", "info", "--format"]:
            return subprocess.CompletedProcess(command, 0, '"27.0.0"', "")
        if command[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(command, 1, "", "not found")
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", fake_run)
    health = adapter.doctor(mode="paddle-vl")

    assert health["ok"] is False
    assert health["mode"] == "paddle-vl"
    assert health["missing"] == [adapter._image()]


def test_vllm_cpu_layout_mode_is_explicit_experimental_contract() -> None:
    adapter = PaddleOCRVLAdapter(version="3.7.0", manifest_path=MANIFEST)
    assert "paddle-vl-vllm-cpu-layout" in adapter.manifest["modes"]
    options = adapter.manifest["mode_options"]["paddle-vl-vllm-cpu-layout"]
    assert options["vl_rec_backend"] == "vllm-server"
    assert options["device"] == "cpu"
    assert options["experimental"] is True


def test_vllm_cpu_layout_doctor_uses_service_contract(monkeypatch) -> None:
    adapter = PaddleOCRVLAdapter(version="3.7.0", manifest_path=MANIFEST)
    monkeypatch.setattr(
        PaddleOCRVLAdapter,
        "command_exists",
        staticmethod(lambda command: command == "docker"),
    )

    def fake_run(command, **kwargs):
        if command[:3] == ["docker", "info", "--format"]:
            return subprocess.CompletedProcess(command, 0, '"29.2.1"', "")
        if command[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(command, 0, '"sha256:vllm"', "")
        if command[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(command, 0, "true", "")
        raise AssertionError(command)

    monkeypatch.setattr(subprocess, "run", fake_run)
    health = adapter.doctor(mode="paddle-vl-vllm-cpu-layout")

    assert health["ok"] is True
    assert health["service_running"] is True
    assert health["mode"] == "paddle-vl-vllm-cpu-layout"
