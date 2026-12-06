from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACK_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "pdfjs-structure-v1"
RUN_ROOT = PROJECT_ROOT / "benchmarks" / "runs" / "pdfjs-structure-matrix-v2-20260804"
REPORT_PATH = PROJECT_ROOT / "benchmarks" / "reports" / "pdfjs-structure-conversion-matrix-v2-20260804.json"
PROFILES = [
    ("opendataloader-pdf", "local-fast", "2.5.0"),
    ("native-pdf-object", "born-digital-safe", "1.0.0"),
    ("resilient-local-pdf", "semantic-first-safe-fallback", "1.1.0"),
]


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def run_one(source: Path, framework: str, mode: str, version: str) -> dict[str, Any]:
    run_id = f"{source.stem}-{framework}-{version}-{mode}"
    run_dir = RUN_ROOT / run_id
    command = [
        sys.executable,
        "-m",
        "pipeline.cli",
        "convert",
        "--framework",
        framework,
        "--version",
        version,
        "--mode",
        mode,
        "--input",
        str(source),
        "--output-root",
        str(RUN_ROOT),
        "--run-id",
        run_id,
    ]
    started = time.monotonic()
    execution_reused = (run_dir / "run.json").is_file()
    if not execution_reused:
        try:
            process = subprocess.run(
                command,
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
            exit_code = process.returncode
            stderr_tail = (process.stderr or "")[-3000:]
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            stderr_tail = f"TimeoutExpired: {exc}"
    else:
        exit_code = 0
        stderr_tail = "existing run reused"
    wall_seconds = time.monotonic() - started
    run = read_json(run_dir / "run.json") if (run_dir / "run.json").is_file() else {}
    if execution_reused and run.get("status") == "FAILED":
        exit_code = 2
    document_path = run_dir / "document.json"
    html_path = run_dir / "document.html"
    document = read_json(document_path) if document_path.is_file() else {}
    html = html_path.read_text(encoding="utf-8") if html_path.is_file() else ""
    blocks = document.get("blocks") or []
    facsimile_pages = document.get("facsimile", {}).get("pages") or []
    return {
        "source": source.name,
        "framework": framework,
        "mode": mode,
        "version": version,
        "run_id": run_id,
        "run_status": str(run.get("status") or "NO_RUN_RECORD"),
        "execution_reused": execution_reused,
        "exit_code": exit_code,
        "wall_seconds": round(wall_seconds, 6),
        "adapter_seconds": float(run.get("elapsed_seconds") or 0),
        "error": str(run.get("error") or stderr_tail),
        "blocks": len(blocks),
        "represented_pages": len({int(item.get("page") or 0) for item in blocks}),
        "review_blocks": sum(
            bool(item.get("natural_language", {}).get("requires_review"))
            for item in blocks
            if isinstance(item, dict)
        ),
        "replacement_characters": html.count("\ufffd"),
        "undecodable_markers": html.count("⟦UNDECODABLE_GLYPH"),
        "copy_controls": html.count('class="block-copy"'),
        "facsimile_pages": len(facsimile_pages),
        "pdf_object_layer_status": str(
            document.get("pdf_object_layer", {}).get("status") or "NOT_PRESENT"
        ),
        "selected_route": str(
            document.get("conversion_route", {}).get("selected") or framework
        ),
    }


def main() -> int:
    manifest = read_json(PACK_ROOT / "manifest.json")
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    runs: list[dict[str, Any]] = []
    for sample in manifest["samples"]:
        source = PACK_ROOT / sample["filename"]
        for framework, mode, version in PROFILES:
            item = run_one(source, framework, mode, version)
            runs.append(item)
            print(
                json.dumps(
                    {
                        "source": item["source"],
                        "framework": framework,
                        "status": item["run_status"],
                        "exit_code": item["exit_code"],
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
    profile_summaries: dict[str, dict[str, Any]] = {}
    for framework, _, _ in PROFILES:
        items = [item for item in runs if item["framework"] == framework]
        profile_summaries[framework] = {
            "documents": len(items),
            "completed": sum(item["run_status"] == "COMPLETED" for item in items),
            "needs_review": sum(item["run_status"] == "NEEDS_REVIEW" for item in items),
            "failed": sum(item["run_status"] == "FAILED" for item in items),
            "process_failures": sum(
                int(item["exit_code"]) != 0 or item["run_status"] == "FAILED"
                for item in items
            ),
            "adapter_seconds": round(sum(float(item["adapter_seconds"]) for item in items), 3),
            "blocks": sum(int(item["blocks"]) for item in items),
            "review_blocks": sum(int(item["review_blocks"]) for item in items),
            "replacement_characters": sum(
                int(item["replacement_characters"]) for item in items
            ),
            "undecodable_markers": sum(int(item["undecodable_markers"]) for item in items),
            "facsimile_pages": sum(int(item["facsimile_pages"]) for item in items),
            "selected_routes": {
                route: sum(item["selected_route"] == route for item in items)
                for route in sorted({str(item["selected_route"]) for item in items})
            },
        }
    report = {
        "schema_version": "pdfjs-structure-conversion-matrix-v2",
        "status": "COMPLETED_WITH_FAILURES_RETAINED",
        "samples": len(manifest["samples"]),
        "profiles": len(PROFILES),
        "attempts": len(runs),
        "profile_summaries": profile_summaries,
        "runs": runs,
        "claim_boundary": (
            "A complete same-source development matrix. FAILED and NEEDS_REVIEW attempts remain "
            "in the denominator. No semantic Gold, visual equivalence or browser clipboard score "
            "is inferred from process completion."
        ),
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(profile_summaries, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
