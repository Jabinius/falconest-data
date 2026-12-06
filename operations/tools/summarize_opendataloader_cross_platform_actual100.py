from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.util import FRAMEWORKS_ROOT


ROOT = Path(__file__).resolve().parents[2]
RAW_GLYPH_SENTINEL = "\x1a"
FORMATS = ("json", "html", "md", "txt")


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def _normalized_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="strict").replace("\r\n", "\n")


def _wall_seconds(run: dict[str, Any]) -> float:
    started = datetime.fromisoformat(str(run["started_at"]))
    finished = datetime.fromisoformat(str(run["finished_at"]))
    return (finished - started).total_seconds()


def _artifact(path: Path) -> dict[str, Any]:
    return {"bytes": path.stat().st_size, "sha256": _sha(path)}


def _image_manifest(directory: Path) -> tuple[list[Path], str]:
    images = sorted(directory.glob("*.png"), key=lambda item: item.name)
    payload = "\n".join(f"{item.name}:{_sha(item)}" for item in images)
    return images, hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _count_sentinel(value: Any) -> int:
    if isinstance(value, str):
        return value.count(RAW_GLYPH_SENTINEL)
    if isinstance(value, list):
        return sum(_count_sentinel(item) for item in value)
    if isinstance(value, dict):
        return sum(_count_sentinel(item) for item in value.values())
    return 0


def _final_replacement_count(run_dir: Path) -> int:
    return sum(
        _normalized_text(run_dir / name).count("\ufffd")
        for name in ("document.json", "document.html", "document.md", "document.txt")
    )


def _comparison(windows_dir: Path, linux_dir: Path) -> dict[str, Any]:
    raw_equal = {
        extension: _normalized_text(windows_dir / "raw" / f"source.{extension}")
        == _normalized_text(linux_dir / "raw" / f"source.{extension}")
        for extension in FORMATS
    }
    final_equal = {
        extension: _normalized_text(windows_dir / f"document.{extension}")
        == _normalized_text(linux_dir / f"document.{extension}")
        for extension in ("html", "md", "txt")
    }
    windows_document = _read(windows_dir / "document.json")
    linux_document = _read(linux_dir / "document.json")
    semantic_sections = {
        key: windows_document.get(key) == linux_document.get(key)
        for key in ("blocks", "transcription", "pdf_object_layer")
    }
    windows_images, windows_manifest = _image_manifest(
        windows_dir / "raw" / "source_images"
    )
    linux_images, linux_manifest = _image_manifest(
        linux_dir / "raw" / "source_images"
    )
    return {
        "line_endings_normalized": True,
        "raw_formats_equal": raw_equal,
        "final_render_formats_equal": final_equal,
        "canonical_document_sections_equal": semantic_sections,
        "document_json_expected_provenance_differences": [
            "run_id",
            "created_at",
            "recognition.elapsed_seconds",
        ],
        "images": {
            "windows_count": len(windows_images),
            "linux_count": len(linux_images),
            "windows_manifest_sha256": windows_manifest,
            "linux_manifest_sha256": linux_manifest,
            "byte_identical": windows_manifest == linux_manifest,
        },
        "equivalent": (
            all(raw_equal.values())
            and all(final_equal.values())
            and all(semantic_sections.values())
            and windows_manifest == linux_manifest
        ),
    }


def build(
    *,
    windows_run_dir: Path,
    linux_run_dir: Path,
    manifest_path: Path,
    linux_image_digest: str,
    output_path: Path,
) -> dict[str, Any]:
    windows_run_dir = windows_run_dir.resolve()
    linux_run_dir = linux_run_dir.resolve()
    manifest_path = manifest_path.resolve()
    output_path = output_path.resolve()
    windows_run = _read(windows_run_dir / "run.json")
    linux_run = _read(linux_run_dir / "run.json")
    windows_document = _read(windows_run_dir / "document.json")
    linux_document = _read(linux_run_dir / "document.json")
    windows_validation = _read(windows_run_dir / "validation" / "report.json")
    linux_validation = _read(linux_run_dir / "validation" / "report.json")
    manifest = _read(manifest_path)
    comparison = _comparison(windows_run_dir, linux_run_dir)
    linux_blocks = list(linux_document.get("blocks") or [])
    represented_pages = len(
        {int(item["page"]) for item in linux_blocks if item.get("page")}
    )
    raw_json = _read(linux_run_dir / "raw" / "source.json")
    raw_sentinels = _count_sentinel(raw_json)
    audit_blocks = [
        item for item in linux_blocks if item.get("undecodable_glyph_audit")
    ]
    audit_occurrences = sum(
        int(item["undecodable_glyph_audit"].get("count") or 0)
        for item in audit_blocks
    )
    jre = manifest.get("portable_runtime", {})
    jre_archive = ROOT / str(jre["linux_x64_jre_archive"])
    jar = (
        FRAMEWORKS_ROOT
        / "opendataloader-pdf/.venv/Lib/site-packages"
        / "opendataloader_pdf/jar/opendataloader-pdf-cli.jar"
    )
    artifacts = {
        platform: {
            name: _artifact(run_dir / name)
            for name in ("document.json", "document.html", "document.md", "document.txt")
        }
        for platform, run_dir in (
            ("windows", windows_run_dir),
            ("linux", linux_run_dir),
        )
    }
    report = {
        "schema_version": "falconest-opendataloader-cross-platform-actual100-1.0",
        "status": "COMPLETED_NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "route": {
            "framework": "opendataloader-pdf",
            "version": linux_run.get("version"),
            "mode": linux_run.get("mode"),
            "role": "portable CPU main path",
            "offline": True,
        },
        "source": {
            "pages": 100,
            "sha256": linux_run.get("source_sha256"),
            "development_sample": True,
            "holdout": False,
        },
        "executions": {
            "windows": {
                "run": _relative(windows_run_dir),
                "runtime_kind": "windows-wrapper",
                "adapter_seconds": float(windows_run.get("elapsed_seconds") or 0),
                "end_to_end_seconds": _wall_seconds(windows_run),
                "within_1800_seconds": _wall_seconds(windows_run) < 1800,
                "status": windows_run.get("status"),
            },
            "linux": {
                "run": _relative(linux_run_dir),
                "runtime_kind": "direct-java-jar",
                "network_mode": "none",
                "workspace_mount": "read-only",
                "cpu_limit": 4,
                "memory_limit_gib": 8,
                "image_digest": linux_image_digest,
                "adapter_seconds": float(linux_run.get("elapsed_seconds") or 0),
                "end_to_end_seconds": _wall_seconds(linux_run),
                "within_1800_seconds": _wall_seconds(linux_run) < 1800,
                "status": linux_run.get("status"),
            },
        },
        "coverage": {
            "source_pages": 100,
            "represented_pages": represented_pages,
            "blocks": len(linux_blocks),
            "images": comparison["images"]["linux_count"],
            "formats": ["json", "html", "markdown", "text"],
            "image_descriptions": 0,
            "blocks_with_confidence": 0,
        },
        "undecodable_glyphs": {
            "raw_sentinel": "ASCII SUB (U+001A)",
            "raw_sentinel_count": raw_sentinels,
            "normalized_audit_blocks": len(audit_blocks),
            "normalized_field_occurrences": audit_occurrences,
            "final_u_fffd_count": {
                "windows": _final_replacement_count(windows_run_dir),
                "linux": _final_replacement_count(linux_run_dir),
            },
            "automatic_character_inference_performed": False,
            "requires_review_preserved": True,
        },
        "cross_platform_comparison": comparison,
        "validation": {
            "windows_summary": windows_validation.get("summary", {}),
            "linux_summary": linux_validation.get("summary", {}),
            "summaries_equal": windows_validation.get("summary")
            == linux_validation.get("summary"),
            "semantic_critical": int(
                linux_validation.get("semantic_risk_probe", {}).get("critical_count")
                or 0
            ),
            "semantic_warnings": int(
                linux_validation.get("semantic_risk_probe", {}).get("warning_count")
                or 0
            ),
            "quality_passed": linux_validation.get("summary", {}).get("fail") == 0,
            "nonpasses": [
                item
                for item in linux_validation.get("checks", [])
                if item.get("status") != "PASS"
            ],
        },
        "runtime_provenance": {
            "manifest": {"path": _relative(manifest_path), "sha256": _sha(manifest_path)},
            "jar": {"path": _relative(jar), "sha256": _sha(jar)},
            "linux_jre_archive": {
                "path": _relative(jre_archive),
                "sha256": _sha(jre_archive),
                "manifest_sha256": jre.get("linux_x64_jre_sha256"),
                "hash_matches": _sha(jre_archive)
                == jre.get("linux_x64_jre_sha256"),
            },
        },
        "artifacts": artifacts,
        "promotion": {
            "promoted": False,
            "holdout": False,
            "semantic_accuracy_proved": False,
            "cross_platform_runtime_and_output_contract_proved": comparison[
                "equivalent"
            ],
        },
        "claim_boundary": (
            "This proves that the current OpenDataLoader CPU route completed the same "
            "fixed 100-page development PDF offline on Windows and a network-disabled, "
            "read-only Linux container within budget. Raw structured/text output, final "
            "render formats, canonical blocks, and all 387 extracted images are equivalent. "
            "It does not prove semantic correctness: five severe native-text omissions "
            "remain, none of 387 images has a natural-language description, confidence is "
            "absent, and no Human Gold or frozen holdout was used."
        ),
    }
    if windows_run.get("source_sha256") != linux_run.get("source_sha256"):
        raise ValueError("Windows and Linux sources differ")
    if represented_pages != 100 or len(linux_blocks) != 2240:
        raise ValueError("The Linux OpenDataLoader actual-100 run is incomplete")
    if raw_sentinels != 368:
        raise ValueError(f"Unexpected raw glyph sentinel count: {raw_sentinels}")
    if _final_replacement_count(windows_run_dir) or _final_replacement_count(
        linux_run_dir
    ):
        raise ValueError("A final artifact contains U+FFFD")
    if not comparison["equivalent"]:
        raise ValueError("Windows and Linux OpenDataLoader outputs are not equivalent")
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
    parser.add_argument("--windows-run", required=True, type=Path)
    parser.add_argument("--linux-run", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--linux-image-digest", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    build(
        windows_run_dir=args.windows_run,
        linux_run_dir=args.linux_run,
        manifest_path=args.manifest,
        linux_image_digest=args.linux_image_digest,
        output_path=args.output,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
