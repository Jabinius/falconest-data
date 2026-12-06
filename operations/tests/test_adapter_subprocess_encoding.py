from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from pipeline.adapters.base import ConversionResult, FrameworkAdapter


ROOT = Path(__file__).resolve().parents[1]


class _EncodingProbeAdapter(FrameworkAdapter):
    def doctor(self) -> dict[str, object]:
        return {"ok": True}

    def convert(self, source: Path, raw_dir: Path, mode: str) -> ConversionResult:
        raise NotImplementedError


def test_adapter_subprocess_logs_are_utf8_and_decode_errors_are_nonfatal(
    tmp_path: Path,
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"framework": "encoding-probe"}), encoding="utf-8"
    )
    adapter = _EncodingProbeAdapter("test", manifest)
    logs = tmp_path / "logs"

    _, completed = adapter._run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "sys.stdout.buffer.write(bytes.fromhex("
                "'e4b8ade69687e585ace5bc8f20ceb1')); "
                "sys.stderr.buffer.write(b'bad-byte:' + bytes([255]))"
            ),
        ],
        env=dict(__import__("os").environ),
        cwd=tmp_path,
        log_dir=logs,
    )

    assert completed.stdout == "中文公式 α"
    assert (logs / "stdout.log").read_text(encoding="utf-8") == "中文公式 α"
    assert (logs / "stderr.log").read_text(encoding="utf-8") == "bad-byte:\ufffd"


def test_all_pipeline_text_subprocesses_pin_utf8_with_replacement() -> None:
    missing: list[str] = []
    for path in (ROOT / "pipeline").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            if not (
                isinstance(function, ast.Attribute)
                and isinstance(function.value, ast.Name)
                and function.value.id == "subprocess"
                and function.attr == "run"
            ):
                continue
            keywords = {item.arg: item.value for item in node.keywords if item.arg}
            text_value = keywords.get("text")
            if not (
                isinstance(text_value, ast.Constant) and text_value.value is True
            ):
                continue
            encoding = keywords.get("encoding")
            errors = keywords.get("errors")
            if not (
                isinstance(encoding, ast.Constant)
                and encoding.value == "utf-8"
                and isinstance(errors, ast.Constant)
                and errors.value == "replace"
            ):
                relative = path.relative_to(ROOT)
                missing.append(f"{relative}:{node.lineno}")

    assert missing == []
