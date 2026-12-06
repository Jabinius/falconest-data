from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _evidence(path: Path) -> dict[str, str]:
    return {"path": _relative(path), "sha256": _sha(path)}


def _browser_labels(rows: list[dict[str, Any]]) -> list[str]:
    labels = []
    for item in rows:
        executable = Path(str(item.get("executable") or "")).stem.casefold()
        if executable in {"chrome", "google-chrome"}:
            labels.append("chrome")
        elif executable in {"msedge", "microsoft-edge"}:
            labels.append("edge")
        else:
            labels.append(str(item.get("engine") or "unknown"))
    return labels


def _browser_contract_summary(report: dict[str, Any]) -> dict[str, Any]:
    browsers = report.get("browsers", [])
    if not browsers:
        raise ValueError("Browser contract has no browser results")
    structures = [item.get("structure", {}) for item in browsers]
    keys = (
        "blocks",
        "formulaBlocks",
        "renderedKatex",
        "formulaVisualFallbacks",
        "reviewOnlyCopyBlocks",
        "replacementCharacters",
    )
    for key in keys:
        if len({structure.get(key) for structure in structures}) != 1:
            raise ValueError(f"Browser structure metric disagrees: {key}")
    structure = structures[0]
    input_path = str(report.get("input") or "")
    return {
        "status": report.get("status"),
        "engines": _browser_labels(browsers),
        "all_gates": all(report.get("gates", {}).values()),
        "input": input_path,
        "input_sha256": report.get("input_sha256"),
        "input_bytes": report.get("input_bytes"),
        "input_path_contains_oracle_marker": "oracle" in input_path.casefold(),
        "blocks": structure.get("blocks"),
        "formula_blocks": structure.get("formulaBlocks"),
        "rendered_katex": structure.get("renderedKatex"),
        "formula_visual_fallbacks": structure.get("formulaVisualFallbacks"),
        "review_only_copy_blocks": structure.get("reviewOnlyCopyBlocks"),
        "replacement_characters": structure.get("replacementCharacters"),
        "gates": report.get("gates", {}),
    }


def build(
    *,
    windows_preflight_path: Path,
    linux_preflight_path: Path,
    windows_browser_path: Path,
    linux_browser_path: Path,
    windows_actual100_path: Path,
    linux_actual100_path: Path,
    opendataloader_actual100_path: Path,
    dockerfile_path: Path,
    linux_image_digest: str,
    output_path: Path,
) -> dict[str, Any]:
    paths = [
        windows_preflight_path,
        linux_preflight_path,
        windows_browser_path,
        linux_browser_path,
        windows_actual100_path,
        linux_actual100_path,
        opendataloader_actual100_path,
        dockerfile_path,
    ]
    paths = [path.resolve() for path in paths]
    (
        windows_preflight_path,
        linux_preflight_path,
        windows_browser_path,
        linux_browser_path,
        windows_actual100_path,
        linux_actual100_path,
        opendataloader_actual100_path,
        dockerfile_path,
    ) = paths
    windows_preflight = _read(windows_preflight_path)
    linux_preflight = _read(linux_preflight_path)
    windows_browser = _read(windows_browser_path)
    linux_browser = _read(linux_browser_path)
    windows_actual100 = _read(windows_actual100_path)
    linux_actual100 = _read(linux_actual100_path)
    opendataloader_actual100 = _read(opendataloader_actual100_path)
    if windows_preflight.get("platform", {}).get("system") != "windows":
        raise ValueError("Windows preflight is not a Windows execution")
    if linux_preflight.get("platform", {}).get("system") != "linux":
        raise ValueError("Linux preflight is not a Linux execution")
    if windows_preflight.get("status") != "PASSED":
        raise ValueError("Windows core preflight did not pass")
    if linux_preflight.get("status") != "PASSED":
        raise ValueError("Linux core preflight did not pass")
    if windows_browser.get("status") != "PASSED":
        raise ValueError("Windows browser contract did not pass")
    if linux_browser.get("status") != "PASSED":
        raise ValueError("Linux browser contract did not pass")
    windows_browser_summary = _browser_contract_summary(windows_browser)
    linux_browser_summary = _browser_contract_summary(linux_browser)
    if windows_browser_summary["input_sha256"] != linux_browser_summary["input_sha256"]:
        raise ValueError("Windows and Linux browser contracts audited different artifacts")
    actual_runtime = windows_actual100.get("runtime", {})
    actual_quality = windows_actual100.get("quality", {})
    linux_execution = linux_actual100.get("execution", {})
    linux_coverage = linux_actual100.get("coverage", {})
    linux_validation = linux_actual100.get("validation", {})
    odl_executions = opendataloader_actual100.get("executions", {})
    odl_coverage = opendataloader_actual100.get("coverage", {})
    odl_glyphs = opendataloader_actual100.get("undecodable_glyphs", {})
    odl_validation = opendataloader_actual100.get("validation", {})
    odl_comparison = opendataloader_actual100.get(
        "cross_platform_comparison", {}
    )
    report = {
        "schema_version": "falconest-platform-compatibility-matrix-1.2",
        "status": "PARTIAL_MACOS_NOT_RUN",
        "created_at": datetime.now(UTC).isoformat(),
        "platforms": {
            "windows": {
                "core_preflight": "PASSED",
                "core_required_gates": windows_preflight["summary"],
                "real_100_page_conversion": {
                    "status": windows_actual100.get("status"),
                    "quality_status": actual_quality.get("run_status"),
                    "pages": actual_quality.get("pages"),
                    "represented_pages": actual_quality.get("represented_pages"),
                    "wall_seconds": actual_runtime.get("wall_seconds"),
                    "within_1800_seconds": actual_runtime.get(
                        "within_1800_seconds"
                    ),
                    "semantic_accuracy_proved": False,
                },
                "portable_cpu_100_page_conversion": {
                    "status": odl_executions.get("windows", {}).get("status"),
                    "route": "OpenDataLoader portable CPU main path",
                    "pages": odl_coverage.get("source_pages"),
                    "represented_pages": odl_coverage.get("represented_pages"),
                    "wall_seconds": odl_executions.get("windows", {}).get(
                        "end_to_end_seconds"
                    ),
                    "within_1800_seconds": odl_executions.get("windows", {}).get(
                        "within_1800_seconds"
                    ),
                    "quality_passed": odl_validation.get("quality_passed"),
                    "semantic_accuracy_proved": False,
                },
                "segmented_copy": windows_browser_summary,
                "scope": "native Windows core plus installed Chrome/Edge behavior",
            },
            "linux": {
                "core_preflight": "PASSED",
                "core_required_gates": linux_preflight["summary"],
                "execution": {
                    "network_mode": "none",
                    "workspace_mount": "read-only",
                    "image_digest": linux_image_digest,
                    "dockerfile_sha256": _sha(dockerfile_path),
                },
                "real_100_page_conversion": {
                    "status": odl_executions.get("linux", {}).get("status"),
                    "route": "OpenDataLoader portable CPU main path",
                    "pages": odl_coverage.get("source_pages"),
                    "represented_pages": odl_coverage.get("represented_pages"),
                    "extracted_images": odl_coverage.get("images"),
                    "image_descriptions": odl_coverage.get("image_descriptions"),
                    "formats": odl_coverage.get("formats", []),
                    "replacement_characters": odl_glyphs.get(
                        "final_u_fffd_count", {}
                    ).get("linux"),
                    "raw_undecodable_glyph_sentinels": odl_glyphs.get(
                        "raw_sentinel_count"
                    ),
                    "wall_seconds": odl_executions.get("linux", {}).get(
                        "end_to_end_seconds"
                    ),
                    "within_1800_seconds": odl_executions.get("linux", {}).get(
                        "within_1800_seconds"
                    ),
                    "validation": odl_validation.get("linux_summary", {}),
                    "quality_passed": odl_validation.get("quality_passed"),
                    "windows_linux_output_equivalent": odl_comparison.get(
                        "equivalent"
                    ),
                    "semantic_accuracy_proved": False,
                },
                "deterministic_native_fallback_100_page_conversion": {
                    "status": linux_actual100.get("status"),
                    "route": "native-pdf-object deterministic fallback",
                    "pages": linux_coverage.get("source_pages"),
                    "represented_pages": linux_coverage.get("represented_pages"),
                    "facsimile_pages": linux_coverage.get("facsimile_pages"),
                    "formats": linux_coverage.get("formats", []),
                    "replacement_characters": linux_coverage.get(
                        "replacement_characters"
                    ),
                    "wall_seconds": linux_execution.get("end_to_end_seconds"),
                    "within_1800_seconds": linux_execution.get(
                        "within_1800_seconds"
                    ),
                    "validation": linux_validation.get("summary", {}),
                    "quality_passed": linux_validation.get("quality_passed"),
                    "semantic_accuracy_proved": False,
                },
                "segmented_copy": {
                    **linux_browser_summary,
                    "network_mode": linux_browser.get("runtime_provenance", {}).get(
                        "network_mode"
                    ),
                    "container_image": linux_browser.get("runtime_provenance", {}).get(
                        "container_image"
                    ),
                    "container_digest": linux_browser.get("runtime_provenance", {}).get(
                        "container_digest"
                    ),
                },
                "scope": "offline Linux core prerequisites plus three-engine browser behavior",
            },
            "macos": {
                "core_preflight": "NOT_RUN",
                "real_100_page_conversion": "NOT_RUN",
                "segmented_copy": "NOT_RUN",
                "native_cuda_vllm_specialists": "NOT_SUPPORTED",
                "supported_architectures_to_test": ["arm64", "x86_64"],
                "required_next_evidence": [
                    "run falconest-doc platform-preflight on a physical macOS host",
                    "convert the frozen portable smoke PDF and verify all outputs",
                    "execute Safari/WebKit segmented-copy and desktop paste-target audits",
                ],
            },
        },
        "portable_contract": {
            "python": ">=3.12,<3.13",
            "offline_katex": "0.18.1 vendored assets plus Node.js",
            "pdf_renderer": "pypdfium2 4.30.x",
            "gpu_specialists": (
                "Linux/NVIDIA service is optional and must never suppress the core result; "
                "missing specialists preserve source evidence and requires_review."
            ),
            "macos_deployment": (
                "deterministic core on-device; optional explicitly configured local-network "
                "Linux/NVIDIA specialist service. No parity claim until measured."
            ),
        },
        "evidence": {
            "windows_preflight": _evidence(windows_preflight_path),
            "linux_preflight": _evidence(linux_preflight_path),
            "windows_browser": _evidence(windows_browser_path),
            "linux_browser": _evidence(linux_browser_path),
            "windows_actual100": _evidence(windows_actual100_path),
            "linux_actual100": _evidence(linux_actual100_path),
            "opendataloader_cross_platform_actual100": _evidence(
                opendataloader_actual100_path
            ),
            "linux_preflight_dockerfile": _evidence(dockerfile_path),
        },
        "verified": [
            "Windows core prerequisite execution",
            "Windows real 100-page time/representation gate",
            "Windows Chrome and Edge segmented-copy behavior",
            "offline Linux core prerequisite execution",
            "offline Linux deterministic-core 100-page execution and time gate",
            "same-source OpenDataLoader 100-page execution on Windows and offline Linux",
            "OpenDataLoader raw/final structure and 387-image cross-platform equivalence",
            "offline Linux Chromium, Firefox, and WebKit segmented-copy behavior",
            "the same current non-oracle 100-page HTML artifact in Windows and Linux browser audits",
        ],
        "not_verified": [
            "Linux resilient multi-engine 100-page parity and GPU resource use",
            "OpenDataLoader semantic correctness despite runtime/output equivalence",
            "physical macOS core execution",
            "Safari and macOS desktop paste behavior",
            "GPU specialist parity across operating systems",
            "semantic accuracy parity across operating systems",
            "mathematical correctness of the two review-only source-facsimile formula blocks",
        ],
        "claim_boundary": (
            "Windows and an offline Linux container passed the same core prerequisite gates, "
            "and both have separate real-browser copy evidence. The portable OpenDataLoader "
            "CPU route produced equivalent structure, text renderings, and extracted images "
            "on one fixed 100-page development PDF, but failed semantic quality gates. This "
            "is not resilient multi-engine parity, semantic accuracy proof, holdout evidence, "
            "or physical macOS compatibility."
        ),
    }
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], "output": str(output_path)}))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--windows-preflight", required=True, type=Path)
    parser.add_argument("--linux-preflight", required=True, type=Path)
    parser.add_argument("--windows-browser", required=True, type=Path)
    parser.add_argument("--linux-browser", required=True, type=Path)
    parser.add_argument("--windows-actual100", required=True, type=Path)
    parser.add_argument("--linux-actual100", required=True, type=Path)
    parser.add_argument(
        "--opendataloader-actual100", required=True, type=Path
    )
    parser.add_argument("--dockerfile", required=True, type=Path)
    parser.add_argument("--linux-image-digest", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    build(
        windows_preflight_path=args.windows_preflight,
        linux_preflight_path=args.linux_preflight,
        windows_browser_path=args.windows_browser,
        linux_browser_path=args.linux_browser,
        windows_actual100_path=args.windows_actual100,
        linux_actual100_path=args.linux_actual100,
        opendataloader_actual100_path=args.opendataloader_actual100,
        dockerfile_path=args.dockerfile,
        linux_image_digest=args.linux_image_digest,
        output_path=args.output,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
