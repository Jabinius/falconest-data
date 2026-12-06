from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = (
    PROJECT_ROOT / "benchmarks" / "reports" / "pdfjs-structure-conversion-matrix-v2-20260804.json"
)
RUN_DIR = (
    PROJECT_ROOT
    / "benchmarks"
    / "runs"
    / "resilient-local-pdf-100p-v4-20260804"
    / "linear-algebra-strang-100p-resilient-v1.2-final"
)
REPORT_PATH = (
    PROJECT_ROOT / "benchmarks" / "reports" / "resilient-local-pdf-v1.2-20260804.json"
)
MEASURED_WALL_SECONDS = 254.602803
RESOURCE_PROFILE_PATH = (
    PROJECT_ROOT
    / "benchmarks"
    / "reports"
    / "resilient-local-pdf-v1.2-resource-profile-windows-20260804.json"
)
HUMAN_REVIEW_PATH = (
    PROJECT_ROOT
    / "benchmarks"
    / "gold-candidates"
    / "resilient-v1.2-human-review-20260804"
    / "manifest.json"
)


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def main() -> int:
    matrix = read_json(MATRIX_PATH)
    profile = matrix["profile_summaries"]["resilient-local-pdf"]
    run = read_json(RUN_DIR / "run.json")
    document = read_json(RUN_DIR / "document.json")
    validation = read_json(RUN_DIR / "validation" / "report.json")
    resource_profile = read_json(RESOURCE_PROFILE_PATH)
    human_review = read_json(HUMAN_REVIEW_PATH)
    html = (RUN_DIR / "document.html").read_text(encoding="utf-8")
    blocks = document.get("blocks") or []
    pages = document.get("facsimile", {}).get("pages") or []
    hash_failures: list[int] = []
    for item in pages:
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
    review_blocks = sum(
        bool(item.get("natural_language", {}).get("requires_review"))
        for item in blocks
    )
    coverage = document.get("native_text_coverage") or {}
    undecodable_glyphs = sum(
        int(item.get("coverage_supplement", {}).get("undecodable_glyphs") or 0)
        for item in blocks
        if isinstance(item, dict)
    )
    referenced_glyphs = sum(
        int(
            item.get("coverage_supplement", {}).get(
                "glyphs_referenced_to_formula_specialist"
            )
            or 0
        )
        for item in blocks
        if isinstance(item, dict)
    )
    formula_specialist = document.get("formula_specialist") or {}
    metrics = validation.get("metrics") or {}
    matrix_gates = {
        "all_16_inputs_have_terminal_outputs": (
            int(profile["completed"]) + int(profile["needs_review"])
            == int(profile["documents"])
            and int(profile["failed"]) == 0
        ),
        "one_primary_failure_selected_native_fallback": profile["selected_routes"]
        == {"native-pdf-object": 1, "opendataloader-pdf": 15},
        "all_32_source_pages_have_facsimile": int(profile["facsimile_pages"]) == 32,
        "matrix_has_no_unicode_replacement_characters": int(
            profile["replacement_characters"]
        )
        == 0,
    }
    semantic_probe = validation.get("semantic_risk_probe") or {}
    hundred_page_gates = {
        "run_terminal_without_process_failure": run.get("status")
        in {"COMPLETED", "NEEDS_REVIEW"},
        "primary_path_preserved": document.get("conversion_route", {}).get("selected")
        == "opendataloader-pdf",
        "primary_error_absent": not bool(
            document.get("conversion_route", {}).get("primary_error")
        ),
        "semantic_probe_has_no_unresolved_risks": (
            int(semantic_probe.get("critical_count") or 0) == 0
            and int(semantic_probe.get("warning_count") or 0) == 0
        ),
        "all_pages_have_editable_representation": represented_pages == expected_pages,
        "every_block_has_copy_control": html.count('class="block-copy"') == len(blocks),
        "every_page_has_verified_facsimile": (
            len(pages) == html.count("data-facsimile-page=") == expected_pages
            and not hash_failures
        ),
        "no_unicode_replacement_characters": "\ufffd" not in html,
        "no_native_undecodable_markers": undecodable_glyphs == 0,
        "under_1800_seconds_per_100_pages": end_to_end_seconds < 1800,
    }
    operational_gate_names = {
        "run_terminal_without_process_failure",
        "primary_path_preserved",
        "primary_error_absent",
        "all_pages_have_editable_representation",
        "every_block_has_copy_control",
        "every_page_has_verified_facsimile",
        "no_unicode_replacement_characters",
        "under_1800_seconds_per_100_pages",
    }
    operational_passed = all(matrix_gates.values()) and all(
        hundred_page_gates[name] for name in operational_gate_names
    )
    semantic_passed = (
        hundred_page_gates["semantic_probe_has_no_unresolved_risks"]
        and hundred_page_gates["no_native_undecodable_markers"]
    )
    status = (
        "PASSED_OPERATIONAL_FAILOVER_GATES_NOT_SEMANTICALLY_PROMOTED"
        if operational_passed and semantic_passed
        else "NEEDS_REVIEW_SEMANTIC_RISK_GATES"
        if operational_passed
        else "FAILED_OPERATIONAL_FAILOVER_GATES"
    )
    report = {
        "schema_version": "resilient-local-pdf-report-v1.2",
        "status": status,
        "matrix": {
            "samples": matrix["samples"],
            "attempts": matrix["attempts"],
            "profile": profile,
            "gates": matrix_gates,
        },
        "hundred_page": {
            "pages": expected_pages,
            "represented_pages": represented_pages,
            "blocks": len(blocks),
            "review_blocks": review_blocks,
            "formula_blocks": int(metrics.get("formula_block_count") or 0),
            "formula_structural_failures": int(
                metrics.get("formula_structural_failures") or 0
            ),
            "facsimile_pages": len(pages),
            "adapter_seconds": float(run.get("elapsed_seconds") or 0),
            "end_to_end_seconds": end_to_end_seconds,
            "measured_wall_seconds": MEASURED_WALL_SECONDS,
            "replacement_characters": html.count("\ufffd"),
            "facsimile_hash_failures": hash_failures,
            "selected_route": document.get("conversion_route", {}).get("selected"),
            "semantic_probe_critical_count": int(
                semantic_probe.get("critical_count") or 0
            ),
            "semantic_probe_warning_count": int(
                semantic_probe.get("warning_count") or 0
            ),
            "semantic_probe_critical": semantic_probe.get("critical", []),
            "native_text_coverage_supplement_pages": int(
                coverage.get("pages_supplemented") or 0
            ),
            "native_text_coverage_page_ids": coverage.get("pages", []),
            "undecodable_glyphs": undecodable_glyphs,
            "glyphs_referenced_to_formula_specialist": referenced_glyphs,
            "formula_specialist_blocks": int(
                formula_specialist.get("formula_blocks_added") or 0
            ),
            "formula_specialist_pages": int(
                formula_specialist.get("pages_with_formulas") or 0
            ),
            "formula_source_visual_fallbacks": int(
                formula_specialist.get("source_visual_fallbacks") or 0
            ),
            "katex_failures": int(metrics.get("katex_failures") or 0),
            "katex_pass_rate": metrics.get("katex_pass_rate"),
            "gates": hundred_page_gates,
        },
        "resource_profile": {
            "status": resource_profile.get("status"),
            "platform": resource_profile.get("platform", {}),
            "wall_seconds": resource_profile.get("runtime", {}).get(
                "wall_seconds"
            ),
            "within_1800_seconds": resource_profile.get("runtime", {}).get(
                "within_1800_seconds"
            ),
            "sampling": resource_profile.get("sampling", {}),
            "memory": resource_profile.get("memory", {}),
            "gpu": resource_profile.get("gpu", []),
            "disk": resource_profile.get("disk", {}),
            "quality": resource_profile.get("quality", {}),
            "claim_boundary": resource_profile.get("claim_boundary", ""),
        },
        "human_review_queue": {
            "status": human_review.get("status"),
            "counts": human_review.get("counts", {}),
            "review_policy": human_review.get("review_policy", {}),
            "score_eligible": human_review.get("score_eligible"),
            "holdout": human_review.get("holdout"),
            "manifest": str(HUMAN_REVIEW_PATH),
            "review_page": str(HUMAN_REVIEW_PATH.parent / "review.html"),
            "claim_boundary": human_review.get("claim_boundary", ""),
        },
        "unmeasured": [
            "semantic text accuracy on the structure pack",
            "form interaction and XFA behavior",
            "annotation appearance equivalence",
            "tag-tree semantic reading order",
            "macOS execution",
            "peak RAM and VRAM on Linux and macOS",
            "human-verified formula semantic accuracy",
        ],
        "claim_boundary": (
            "The deterministic failover policy closes one observed primary parser failure and "
            "keeps all failures/reviews in the denominator. The 100-page run proves operational "
            "completion, dual-layer integrity and time budget on one development document. "
            "Gold-free probes detected severe native-text-anchor omissions on six pages. "
            "Auditable supplements reduced critical omissions to zero without replacing the "
            "primary output; three undecodable native glyphs now point to appended formula "
            "specialist evidence. Two residual malformed formulas retain source-PDF crops. "
            "All supplements remain review-only. This does not prove semantic accuracy or "
            "universal 100% conversion."
        ),
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "matrix": report["matrix"],
                "hundred_page": report["hundred_page"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"].startswith("PASSED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
