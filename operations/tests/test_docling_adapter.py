from __future__ import annotations

import subprocess
from pathlib import Path

from pipeline.adapters.docling import DoclingAdapter


ROOT = Path(__file__).resolve().parents[2]


def _adapter(version: str = "2.114.0") -> DoclingAdapter:
    return DoclingAdapter(
        version=version,
        manifest_path=ROOT / "frameworks" / "docling" / "versions" / version / "manifest.json",
    )


def test_explicit_device_suffix_is_parsed_without_environment() -> None:
    assert DoclingAdapter._mode_parts("standard-accurate-cpu") == (
        "standard-accurate",
        "cpu",
    )
    assert DoclingAdapter._mode_parts("standard-fast-cuda") == (
        "standard-fast",
        "cuda",
    )


def test_cpu_mode_builds_cpu_command_and_keeps_table_accuracy(tmp_path: Path) -> None:
    adapter = _adapter()
    captured: dict[str, object] = {}
    run_dir = tmp_path / "run"

    def fake_run(command: list[str], **kwargs: object) -> tuple[float, subprocess.CompletedProcess[str]]:
        captured["command"] = command
        output = run_dir
        output.mkdir(parents=True, exist_ok=True)
        (output / "result.md").write_text("# result\n", encoding="utf-8")
        (output / "result.json").write_text("{}\n", encoding="utf-8")
        return 0.01, subprocess.CompletedProcess(command, 0, "", "")

    adapter._run = fake_run  # type: ignore[method-assign]
    adapter._needs_ocr = staticmethod(lambda source: False)  # type: ignore[method-assign]
    result = adapter.convert(
        ROOT / "benchmarks" / "external" / "omnidocbench-v1.7" / "pdf-gap-v1-20260807" / "p004.pdf",
        run_dir,
        "standard-accurate-cpu",
    )

    command = captured["command"]
    assert isinstance(command, list)
    assert command[command.index("--device") + 1] == "cpu"
    assert command[command.index("--table-mode") + 1] == "accurate"
    assert result.markdown_path is not None and result.markdown_path.is_file()
    assert result.structured_path is not None and result.structured_path.is_file()


def test_doctor_reports_both_supported_devices() -> None:
    health = _adapter().doctor()
    assert health["supported_devices"] == ["cpu", "cuda"]
