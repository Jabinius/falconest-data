from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from pipeline.platform_preflight import run_preflight, write_preflight


ROOT = Path(__file__).resolve().parents[1]


def test_platform_preflight_executes_required_core_contract(tmp_path: Path) -> None:
    report = run_preflight(project_root=ROOT, scratch_root=tmp_path)
    gates = {gate["id"]: gate for gate in report["gates"]}
    assert report["status"] == "PASSED"
    assert report["summary"]["required_passed"] == report["summary"][
        "required_total"
    ]
    assert report["summary"]["required_total"] == 7
    assert gates["unicode-and-long-path-roundtrip"]["passed"] is True
    assert gates["utf8-subprocess-contract"]["passed"] is True
    assert gates["pdf-read-render-roundtrip"]["passed"] is True
    assert gates["offline-katex-strict-validation"]["passed"] is True
    assert gates["native-nvidia-specialists"]["required"] is False
    assert report["specialist_policy"][
        "core_result_must_exist_without_gpu_specialist"
    ] is True
    assert "unexecuted operating system" in report["claim_boundary"]


def test_missing_offline_formula_assets_is_a_hard_failure(tmp_path: Path) -> None:
    report = run_preflight(project_root=tmp_path, scratch_root=tmp_path)
    katex = next(
        gate
        for gate in report["gates"]
        if gate["id"] == "offline-katex-strict-validation"
    )
    assert report["status"] == "FAILED"
    assert katex["required"] is True
    assert katex["passed"] is False


def test_preflight_report_is_utf8_json(tmp_path: Path) -> None:
    output = tmp_path / "platform.json"
    report = write_preflight(output, project_root=ROOT, scratch_root=tmp_path)
    restored = json.loads(output.read_text(encoding="utf-8", errors="strict"))
    assert restored["status"] == report["status"]
    assert "�" not in output.read_text(encoding="utf-8")


def test_cli_overrides_legacy_windows_console_encoding(tmp_path: Path) -> None:
    output = tmp_path / "platform-cli.json"
    environment = dict(os.environ)
    environment["PYTHONIOENCODING"] = "gbk"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "pipeline.cli",
            "platform-preflight",
            "--output",
            str(output),
            "--scratch-root",
            str(tmp_path),
        ],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        timeout=60,
    )
    assert process.returncode == 0, process.stderr.decode("utf-8", errors="replace")
    stdout = process.stdout.decode("utf-8", errors="strict")
    assert "مرحبا" in stdout
    assert "�" not in stdout
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "PASSED"
