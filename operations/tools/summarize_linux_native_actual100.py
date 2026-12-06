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


def build(
    successful_run: Path,
    failed_run: Path,
    output_path: Path,
    *,
    image_digest: str,
) -> dict[str, Any]:
    successful_run = successful_run.resolve()
    failed_run = failed_run.resolve()
    output_path = output_path.resolve()
    run = _read(successful_run / "run.json")
    document = _read(successful_run / "document.json")
    validation = _read(successful_run / "validation" / "report.json")
    failed = _read(failed_run / "run.json")
    started = datetime.fromisoformat(str(run["started_at"]))
    finished = datetime.fromisoformat(str(run["finished_at"]))
    end_to_end_seconds = (finished - started).total_seconds()
    represented_pages = len(
        {int(item["page"]) for item in document.get("blocks", []) if item.get("page")}
    )
    facsimiles = sorted((successful_run / "raw" / "facsimile").glob("*.png"))
    artifacts = {}
    replacement_characters = 0
    for name in ("document.json", "document.md", "document.html", "document.txt"):
        path = successful_run / name
        text = path.read_text(encoding="utf-8", errors="strict")
        replacement_characters += text.count("\ufffd")
        artifacts[name] = {
            "bytes": path.stat().st_size,
            "sha256": _sha(path),
        }
    semantic = validation.get("semantic_risk_probe", {})
    report = {
        "schema_version": "falconest-linux-native-actual100-1.0",
        "status": "COMPLETED_NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "execution": {
            "platform": "linux-x86_64-container",
            "network_mode": "none",
            "workspace_mount": "read-only",
            "image_digest": image_digest,
            "source_run": _relative(successful_run),
            "source_sha256": run.get("source_sha256"),
            "adapter_seconds": float(run.get("elapsed_seconds") or 0),
            "end_to_end_seconds": end_to_end_seconds,
            "hard_budget_seconds": 1800,
            "within_1800_seconds": end_to_end_seconds < 1800,
            "central_archive": validation.get("central_archive", {}),
        },
        "coverage": {
            "source_pages": 100,
            "represented_pages": represented_pages,
            "blocks": len(document.get("blocks", [])),
            "facsimile_pages": len(facsimiles),
            "formats": ["json", "markdown", "html", "text"],
            "replacement_characters": replacement_characters,
        },
        "validation": {
            "summary": validation.get("summary", {}),
            "semantic_critical": int(semantic.get("critical_count") or 0),
            "semantic_warnings": int(semantic.get("warning_count") or 0),
            "run_status": run.get("status"),
            "quality_passed": validation.get("summary", {}).get("fail") == 0,
        },
        "artifacts": artifacts,
        "facsimile_manifest_sha256": hashlib.sha256(
            "\n".join(f"{path.name}:{_sha(path)}" for path in facsimiles).encode(
                "utf-8"
            )
        ).hexdigest(),
        "preserved_failed_attempt": {
            "run": _relative(failed_run),
            "status": failed.get("status"),
            "error": failed.get("error"),
        },
        "promotion": {
            "promoted": False,
            "holdout": False,
            "semantic_accuracy_proved": False,
        },
        "claim_boundary": (
            "This proves a complete offline Linux execution of the deterministic native-"
            "object core on one fixed 100-page development PDF. It completed within budget "
            "and preserved all pages and formats, but the Gold-free semantic probe failed; "
            "it is not a quality pass, resilient-router parity result, holdout score, or "
            "proof of macOS compatibility."
        ),
    }
    if represented_pages != 100 or len(facsimiles) != 100:
        raise ValueError("The Linux actual-100 run is incomplete")
    if replacement_characters:
        raise ValueError("The Linux actual-100 run contains U+FFFD")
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
    parser.add_argument("--successful-run", required=True, type=Path)
    parser.add_argument("--failed-run", required=True, type=Path)
    parser.add_argument("--image-digest", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    build(
        args.successful_run,
        args.failed_run,
        args.output,
        image_digest=args.image_digest,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
