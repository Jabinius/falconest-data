from __future__ import annotations

from pathlib import Path

import pytest

import pipeline.validation.report as report_module


def _validation_dir(root: Path) -> Path:
    value = root / "run" / "validation"
    value.mkdir(parents=True)
    for name in ("report.json", "report.md", "report.html"):
        (value / name).write_text("{}", encoding="utf-8")
    return value


def test_default_central_archive_is_optional_on_readonly_deployment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    validation = _validation_dir(tmp_path)
    not_a_directory = tmp_path / "read-only-project-root"
    not_a_directory.write_text("file blocks mkdir", encoding="utf-8")
    monkeypatch.setattr(report_module, "PROJECT_ROOT", not_a_directory)
    monkeypatch.delenv("FALCONEST_VALIDATION_ARCHIVE_ROOT", raising=False)
    result = report_module._archive_validation_outputs(
        validation_dir=validation,
        source=tmp_path / "source.pdf",
        run_id="run-id",
    )
    assert result["status"] == "SKIPPED_UNWRITABLE_DEFAULT"
    assert result["required_for_run"] is False
    assert "Error" in result["error"]


def test_explicit_archive_path_failure_is_not_silenced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    validation = _validation_dir(tmp_path)
    not_a_directory = tmp_path / "explicit-archive"
    not_a_directory.write_text("file blocks mkdir", encoding="utf-8")
    monkeypatch.setenv("FALCONEST_VALIDATION_ARCHIVE_ROOT", str(not_a_directory))
    with pytest.raises(OSError):
        report_module._archive_validation_outputs(
            validation_dir=validation,
            source=tmp_path / "source.pdf",
            run_id="run-id",
        )


def test_archive_can_be_explicitly_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    validation = _validation_dir(tmp_path)
    monkeypatch.setenv("FALCONEST_VALIDATION_ARCHIVE_ROOT", "disabled")
    result = report_module._archive_validation_outputs(
        validation_dir=validation,
        source=tmp_path / "source.pdf",
        run_id="run-id",
    )
    assert result == {
        "status": "DISABLED",
        "path": None,
        "required_for_run": False,
    }
