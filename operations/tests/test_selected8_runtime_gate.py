from __future__ import annotations

import json
from pathlib import Path

from scripts import gate_selected8_clean_runtime as gate


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmarks/cases/budgeted-structure-mineru-selected8-runtime-20260805/manifest.json"


def test_shared_gpu_load_blocks_conversion_before_start(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        gate,
        "gpu_sample",
        lambda executable: [
            {
                "index": 0,
                "name": "test-gpu",
                "memory_total_mib": 16376,
                "memory_used_mib": 5000,
                "utilization_percent": 35,
                "temperature_c": 41,
            }
        ],
    )
    monkeypatch.setattr(gate.shutil, "which", lambda name: "nvidia-smi.exe")
    report = gate.build(MANIFEST, tmp_path / "gate.json", 2, 0, 10, 1000)
    assert report["status"] == "BLOCKED_SHARED_GPU_LOAD"
    assert report["preflight"]["conversion_started"] is False
    assert "GPU0_UTILIZATION>10%" in report["blockers"]


def test_low_interference_gate_can_authorize_next_stage_without_running_it(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        gate,
        "gpu_sample",
        lambda executable: [
            {
                "index": 0,
                "name": "test-gpu",
                "memory_total_mib": 16376,
                "memory_used_mib": 5000,
                "utilization_percent": 1,
                "temperature_c": 41,
            }
        ],
    )
    monkeypatch.setattr(gate.shutil, "which", lambda name: "nvidia-smi.exe")
    report = gate.build(MANIFEST, tmp_path / "gate.json", 2, 0, 10, 1000)
    assert report["status"] == "READY_FOR_CLEAN_SELECTED8_RUNTIME"
    assert report["preflight"]["timing_authoritative"] is True
    assert report["preflight"]["conversion_started"] is False
