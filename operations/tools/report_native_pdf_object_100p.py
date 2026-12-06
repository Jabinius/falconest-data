from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUN_DIR = (
    PROJECT_ROOT
    / "benchmarks"
    / "runs"
    / "native-pdf-object-100p-v3-20260804"
    / "linear-algebra-strang-100p-native-v3"
)
REPORT_PATH = (
    PROJECT_ROOT
    / "benchmarks"
    / "reports"
    / "native-pdf-object-100p-dual-layer-v3-20260804.json"
)


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def main() -> int:
    run = read_json(RUN_DIR / "run.json")
    document = read_json(RUN_DIR / "document.json")
    validation = read_json(RUN_DIR / "validation" / "report.json")
    raw = read_json(RUN_DIR / "raw" / "native-pdf-object.json")
    html = (RUN_DIR / "document.html").read_text(encoding="utf-8")
    blocks = document.get("blocks") or []
    facsimile_pages = document.get("facsimile", {}).get("pages") or []
    hash_failures: list[int] = []
    for item in facsimile_pages:
        asset = RUN_DIR / "raw" / str(item.get("source_asset") or "")
        if not asset.is_file() or hashlib.sha256(asset.read_bytes()).hexdigest() != str(
            item.get("png_sha256") or ""
        ):
            hash_failures.append(int(item.get("page") or 0))
    started = datetime.fromisoformat(str(run["started_at"]))
    finished = datetime.fromisoformat(str(run["finished_at"]))
    end_to_end_seconds = (finished - started).total_seconds()
    expected_pages = int(document.get("source", {}).get("page_count") or 0)
    represented_pages = len({int(item.get("page") or 0) for item in blocks})
    copy_controls = len(re.findall(r'class="block-copy"', html))
    facsimile_nodes = len(re.findall(r"data-facsimile-page=", html))
    page_diagnostics = raw.get("pages") or []
    gates = {
        "run_completed": run.get("status") == "COMPLETED",
        "validation_has_zero_failures": int(
            validation.get("summary", {}).get("fail") or 0
        )
        == 0,
        "all_pages_have_editable_representation": represented_pages == expected_pages,
        "every_block_has_copy_control": copy_controls == len(blocks),
        "every_page_has_verified_facsimile": (
            len(facsimile_pages) == facsimile_nodes == expected_pages
            and not hash_failures
        ),
        "no_unicode_replacement_characters": "\ufffd" not in html,
        "under_1800_seconds_per_100_pages": end_to_end_seconds < 1800,
    }
    report = {
        "schema_version": "native-pdf-object-100p-dual-layer-report-v2",
        "status": "PASSED_NON_SEMANTIC_100P_GATES_NOT_PROMOTED"
        if all(gates.values())
        else "FAILED_100P_GATES",
        "summary": {
            "pages": expected_pages,
            "represented_pages": represented_pages,
            "blocks": len(blocks),
            "copy_controls": copy_controls,
            "facsimile_pages": len(facsimile_pages),
            "adapter_seconds": float(run.get("elapsed_seconds") or 0),
            "end_to_end_seconds": end_to_end_seconds,
            "pages_per_second_end_to_end": (
                expected_pages / end_to_end_seconds if end_to_end_seconds else None
            ),
            "pages_requiring_ocr": sum(
                bool(item.get("requires_ocr")) for item in page_diagnostics
            ),
            "pages_requiring_review": sum(
                bool(item.get("requires_review")) for item in page_diagnostics
            ),
            "undecodable_glyphs": sum(
                int(item.get("undecodable_glyphs") or 0) for item in page_diagnostics
            ),
            "replacement_characters": html.count("\ufffd"),
            "facsimile_hash_failures": hash_failures,
        },
        "gates": gates,
        "unmeasured": [
            "semantic text accuracy",
            "formula reconstruction accuracy",
            "table topology accuracy",
            "reading-order accuracy",
            "cross-renderer pixel equivalence",
            "browser clipboard round-trip",
            "peak RAM and VRAM",
            "Linux and macOS execution",
        ],
        "claim_boundary": (
            "This run proves completion, page representation, segmented-copy controls, "
            "fixed-PDFium facsimile integrity, UTF-8 cleanliness and wall-clock budget on "
            "one 100-page development document. Undecodable glyphs are explicit review "
            "markers rather than silent Unicode replacements. It does not prove semantic "
            "accuracy or universal 100% conversion."
        ),
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], **report["summary"], "gates": gates}, ensure_ascii=False))
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
