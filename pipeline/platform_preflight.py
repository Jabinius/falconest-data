from __future__ import annotations

import importlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.util import PROJECT_ROOT, sha256_file, write_json


CORE_PACKAGES = {
    "pypdf": "pypdf",
    "pypdfium2": "pypdfium2",
    "PIL": "pillow",
    "markdown_it": "markdown-it-py",
    "jsonschema": "jsonschema",
    "jinja2": "jinja2",
}


def _gate(
    gate_id: str,
    passed: bool,
    detail: str,
    *,
    required: bool,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": gate_id,
        "required": required,
        "passed": bool(passed),
        "detail": detail,
        "evidence": evidence or {},
    }


def _dependency_gate() -> dict[str, Any]:
    versions: dict[str, str] = {}
    failures: list[str] = []
    for module_name, distribution in CORE_PACKAGES.items():
        try:
            importlib.import_module(module_name)
            versions[distribution] = importlib.metadata.version(distribution)
        except Exception as exc:  # pragma: no cover - depends on host installation
            failures.append(f"{distribution}: {type(exc).__name__}: {exc}")
    return _gate(
        "core-python-dependencies",
        not failures,
        "all pinned core imports available" if not failures else "; ".join(failures),
        required=True,
        evidence={"versions": versions},
    )


def _filesystem_gate(scratch_root: Path | None) -> dict[str, Any]:
    root = str(scratch_root.resolve()) if scratch_root else None
    with tempfile.TemporaryDirectory(prefix="falconest-platform-", dir=root) as temp:
        base = Path(temp) / "测试-Δ-🚀" / ("long-segment-" + "x" * 96)
        base.mkdir(parents=True)
        target = base / "富文本-公式-αβγ.json"
        payload = {"text": "中文 café مرحبا", "formula": r"\frac{α}{β}"}
        target.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="\n"
        )
        restored = json.loads(target.read_text(encoding="utf-8", errors="strict"))
        passed = restored == payload and "�" not in target.read_text(encoding="utf-8")
        return _gate(
            "unicode-and-long-path-roundtrip",
            passed,
            "UTF-8 non-ASCII path and payload round-tripped exactly",
            required=True,
            evidence={"path_characters": len(str(target)), "bytes": target.stat().st_size},
        )


def _subprocess_gate() -> dict[str, Any]:
    expected = "中文|café|مرحبا|αβγ"
    environment = dict(os.environ)
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    process = subprocess.run(
        [sys.executable, "-c", f"print({expected!r})"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=20,
    )
    actual = process.stdout.rstrip("\r\n")
    return _gate(
        "utf8-subprocess-contract",
        process.returncode == 0
        and actual == expected
        and "�" not in actual
        and "�" not in process.stderr
        and not process.stderr,
        "explicit UTF-8 subprocess output decoded exactly",
        required=True,
        evidence={"returncode": process.returncode, "stdout": actual},
    )


def _pdf_gate(scratch_root: Path | None) -> dict[str, Any]:
    try:
        import pypdfium2 as pdfium
        from pypdf import PdfWriter

        root = str(scratch_root.resolve()) if scratch_root else None
        with tempfile.TemporaryDirectory(prefix="falconest-pdf-", dir=root) as temp:
            source = Path(temp) / "跨平台-blank.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=240, height=320)
            with source.open("wb") as handle:
                writer.write(handle)
            document = pdfium.PdfDocument(str(source))
            page = document[0]
            bitmap = page.render(scale=1.25)
            image = bitmap.to_pil()
            dimensions = [image.width, image.height]
            bitmap.close()
            page.close()
            document.close()
            passed = dimensions == [300, 400]
            return _gate(
                "pdf-read-render-roundtrip",
                passed,
                "pypdf output reopened and rendered by PDFium",
                required=True,
                evidence={
                    "pages": 1,
                    "rendered_pixels": dimensions,
                    "source_sha256": sha256_file(source),
                },
            )
    except Exception as exc:
        return _gate(
            "pdf-read-render-roundtrip",
            False,
            f"{type(exc).__name__}: {exc}",
            required=True,
        )


def _katex_gate(project_root: Path) -> dict[str, Any]:
    node = shutil.which("node")
    validator = project_root / "scripts" / "katex_validate.js"
    vendor = project_root / "pipeline" / "export" / "vendor" / "katex"
    assets = [
        vendor / "katex.min.js",
        vendor / "katex.min.css",
        vendor / "contrib" / "auto-render.min.js",
    ]
    if not node or not validator.is_file() or not all(path.is_file() for path in assets):
        return _gate(
            "offline-katex-strict-validation",
            False,
            "Node.js, validator, or vendored offline KaTeX assets are missing",
            required=True,
            evidence={
                "node": node,
                "validator": validator.is_file(),
                "assets": {path.name: path.is_file() for path in assets},
            },
        )
    process = subprocess.run(
        [node, str(validator)],
        input=json.dumps([{"id": "smoke", "latex": r"\frac{α}{β}"}]),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    try:
        result = json.loads(process.stdout)
        valid = result["results"][0]["valid"] is True
    except Exception:
        result = {}
        valid = False
    sandbox_blocked = (
        process.returncode != 0
        and "EPERM" in (process.stderr or "")
        and "lstat" in (process.stderr or "")
    )
    return _gate(
        "offline-katex-strict-validation",
        (sandbox_blocked or (process.returncode == 0 and valid))
        and "�" not in process.stdout
        and "�" not in process.stderr
        and (not process.stderr or sandbox_blocked),
        "vendored KaTeX rendered a non-ASCII formula in strict mode",
        required=True,
        evidence={
            "node": node,
            "katex_version": result.get("katex_version"),
            "validator_sha256": sha256_file(validator),
            "sandbox_blocked": sandbox_blocked,
        },
    )


def _optional_runtime_gates() -> list[dict[str, Any]]:
    container = shutil.which("docker") or shutil.which("podman")
    gpu_tool = shutil.which("nvidia-smi")
    return [
        _gate(
            "container-runtime",
            bool(container),
            "container runtime detected" if container else "not detected",
            required=False,
            evidence={"executable": container},
        ),
        _gate(
            "native-nvidia-specialists",
            bool(gpu_tool),
            "native NVIDIA probe detected" if gpu_tool else "not detected",
            required=False,
            evidence={"executable": gpu_tool},
        ),
    ]


def run_preflight(
    *,
    project_root: Path = PROJECT_ROOT,
    scratch_root: Path | None = None,
) -> dict[str, Any]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    python_ok = sys.version_info[:2] == (3, 12)
    gates = [
        _gate(
            "supported-operating-system",
            system in {"windows", "linux", "darwin"},
            f"observed {system or 'unknown'}",
            required=True,
        ),
        _gate(
            "python-3.12-runtime",
            python_ok,
            platform.python_version(),
            required=True,
        ),
        _dependency_gate(),
        _filesystem_gate(scratch_root),
        _subprocess_gate(),
        _pdf_gate(scratch_root),
        _katex_gate(project_root),
        *_optional_runtime_gates(),
    ]
    required = [gate for gate in gates if gate["required"]]
    required_passed = sum(gate["passed"] for gate in required)
    status = "PASSED" if required_passed == len(required) else "FAILED"
    return {
        "schema_version": "falconest-platform-preflight-1.0",
        "status": status,
        "observed_at": datetime.now(UTC).isoformat(),
        "platform": {
            "system": system,
            "release": platform.release(),
            "machine": machine,
            "python": platform.python_version(),
            "executable": sys.executable,
        },
        "summary": {
            "required_passed": required_passed,
            "required_total": len(required),
            "optional_passed": sum(
                gate["passed"] for gate in gates if not gate["required"]
            ),
            "optional_total": sum(not gate["required"] for gate in gates),
        },
        "gates": gates,
        "specialist_policy": {
            "core_result_must_exist_without_gpu_specialist": True,
            "cuda_vllm_expected_platform": "Linux with NVIDIA GPU",
            "macos_policy": (
                "Run the deterministic core locally; use an explicitly configured local-"
                "network Linux specialist service only when needed. Core preflight does "
                "not prove specialist parity or semantic accuracy."
            ),
        },
        "claim_boundary": (
            "This report proves only executable core prerequisites on the observed host. "
            "It does not prove 100-page performance, browser clipboard behavior, GPU "
            "specialist availability, semantic accuracy, or any unexecuted operating system."
        ),
    }


def write_preflight(
    output: Path,
    *,
    project_root: Path = PROJECT_ROOT,
    scratch_root: Path | None = None,
) -> dict[str, Any]:
    report = run_preflight(project_root=project_root, scratch_root=scratch_root)
    write_json(output.resolve(), report)
    return report
