from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.adapters.opendataloader import (
    INVALID_GLYPH_MARKER,
    OpenDataLoaderAdapter,
)


def _adapter(tmp_path: Path) -> OpenDataLoaderAdapter:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "framework": "opendataloader-pdf",
                "modes": ["local-fast", "local-cluster"],
            }
        ),
        encoding="utf-8",
    )
    adapter = OpenDataLoaderAdapter(version="2.5.0", manifest_path=manifest)
    adapter.project_root = tmp_path
    jar = (
        tmp_path
        / "frameworks/opendataloader-pdf/.venv/Lib/site-packages"
        / "opendataloader_pdf/jar/opendataloader-pdf-cli.jar"
    )
    jar.parent.mkdir(parents=True)
    jar.write_bytes(b"jar")
    return adapter


def test_linux_uses_direct_java_jar_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _adapter(tmp_path)
    java_home = tmp_path / "linux-jre"
    java = java_home / "bin/java"
    java.parent.mkdir(parents=True)
    java.write_bytes(b"java")
    monkeypatch.setattr(adapter, "_platform_name", lambda: "posix")
    monkeypatch.setenv("FALCONEST_JAVA_HOME", str(java_home))
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["runtime_kind"] == "java-jar"
    assert health["java"] == str(java.resolve())
    launcher = adapter._launcher()
    assert launcher[0] == str(java.resolve())
    assert launcher[1:4] == [
        "-Djava.awt.headless=true",
        "-Dapple.awt.UIElement=true",
        "-jar",
    ]
    assert launcher[4].endswith("opendataloader-pdf-cli.jar")


def test_windows_preserves_existing_wrapper_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _adapter(tmp_path)
    java_home = tmp_path / "windows-jre"
    java = java_home / "bin/java.exe"
    java.parent.mkdir(parents=True)
    java.write_bytes(b"java")
    cli = tmp_path / "frameworks/opendataloader-pdf/.venv/Scripts/opendataloader-pdf.exe"
    cli.parent.mkdir(parents=True)
    cli.write_bytes(b"wrapper")
    monkeypatch.setattr(adapter, "_platform_name", lambda: "nt")
    monkeypatch.setenv("FALCONEST_JAVA_HOME", str(java_home))
    health = adapter.doctor()
    assert health["ok"] is True
    assert health["runtime_kind"] == "windows-wrapper"
    assert adapter._launcher() == [str(cli)]


def test_manifest_pins_official_linux_jre_hash() -> None:
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads(
        (
            root
            / "frameworks/opendataloader-pdf/versions/2.5.0/manifest.json"
        ).read_text(encoding="utf-8")
    )
    runtime = manifest["portable_runtime"]
    archive = root / runtime["linux_x64_jre_archive"]
    import hashlib

    assert archive.is_file()
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == runtime[
        "linux_x64_jre_sha256"
    ]


def test_convert_uses_single_explicit_invalid_glyph_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _adapter(tmp_path)
    java_home = tmp_path / "linux-jre"
    java = java_home / "bin/java"
    java.parent.mkdir(parents=True)
    java.write_bytes(b"java")
    source = tmp_path / "source.pdf"
    source.write_bytes(b"pdf")
    raw_dir = tmp_path / "raw"
    monkeypatch.setattr(adapter, "_platform_name", lambda: "posix")
    monkeypatch.setenv("FALCONEST_JAVA_HOME", str(java_home))

    captured: list[str] = []

    def fake_run(command: list[str], **_: object) -> tuple[float, str]:
        captured.extend(command)
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / "source.md").write_text("ok", encoding="utf-8")
        (raw_dir / "source.json").write_text("{}", encoding="utf-8")
        return 1.0, ""

    monkeypatch.setattr(adapter, "_run", fake_run)
    adapter.convert(source, raw_dir, "local-fast")
    marker_index = captured.index("--replace-invalid-chars") + 1
    assert captured[marker_index] == INVALID_GLYPH_MARKER
    assert len(INVALID_GLYPH_MARKER) == 1
    assert INVALID_GLYPH_MARKER not in {"?", "\ufffd"}
