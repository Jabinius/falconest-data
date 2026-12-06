"""Audit source-image fallback coverage for residual display-formula blocks."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.normalize.formula_syntax import formula_renderability_risks


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _html_block_contains(html: str, block_id: str, *needles: str) -> bool:
    """Check fallback markers inside the block's own HTML section only."""
    escaped = re.escape(block_id)
    match = re.search(
        rf'<section[^>]*data-block-id="{escaped}"[^>]*>.*?</section>',
        html,
        flags=re.DOTALL,
    )
    return bool(match and all(needle in match.group(0) for needle in needles))


def _katex_failures(run_dir: Path) -> dict[int, tuple[str, str]]:
    """Return KaTeX failures keyed by formula ordinal, if an artifact exists.

    The validator uses synthetic ids (f1, f2, ...), while normalized document
    blocks use page/block ids.  The validation list is ordered with the formula
    blocks, so ordinal matching avoids guessing from OCR text.
    """
    path = run_dir / "validation" / "katex.json"
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, list):
        return {}
    failures: dict[int, tuple[str, str]] = {}
    for ordinal, item in enumerate(value):
        if not isinstance(item, dict) or item.get("ok") is not False:
            continue
        formula_id = str(item.get("id") or "")
        if formula_id:
            failures[ordinal] = (formula_id, str(item.get("error") or ""))
    return failures


def audit(run_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    document = _read(run_dir / "document.json")
    validation = _read(run_dir / "validation" / "report.json")
    html = (run_dir / "document.html").read_text(encoding="utf-8", errors="strict")
    katex_failures = _katex_failures(run_dir)
    residuals: list[dict[str, Any]] = []
    formula_ordinal = 0
    for block in document.get("blocks", []):
        if not isinstance(block, dict) or block.get("type") != "formula":
            continue
        current_formula_ordinal = formula_ordinal
        formula_ordinal += 1
        latex = str(block.get("latex") or "")
        risks = formula_renderability_risks(latex)
        block_id = str(block.get("id") or "")
        katex_failure = katex_failures.get(current_formula_ordinal)
        katex_error = katex_failure[1] if katex_failure else None
        if not risks and katex_failure is None:
            continue
        if katex_error is not None:
            risks = [*risks, "katex_parse_failure"]
        fallback = block.get("formula_visual_fallback")
        asset_path: Path | None = None
        asset_ok = False
        hash_ok = False
        html_ok = False
        if isinstance(fallback, dict):
            source_asset = fallback.get("source_asset")
            if isinstance(source_asset, str) and source_asset:
                candidate = (run_dir / "raw" / source_asset).resolve()
                root = (run_dir / "raw").resolve()
                if candidate.is_file() and root in candidate.parents:
                    asset_path = candidate
                    asset_ok = True
                    expected = str(fallback.get("sha256") or "")
                    hash_ok = bool(expected) and _sha256(candidate) == expected
                    digest = str(fallback.get("sha256") or "")
                    html_ok = _html_block_contains(
                        html,
                        str(block.get("id") or ""),
                        f'data-source-sha256="{digest}"',
                        'class="formula-visual-fallback"',
                    )
        residuals.append(
            {
                "block_id": str(block.get("id") or ""),
                "katex_id": katex_failure[0] if katex_failure else None,
                "risks": risks,
                "katex_error": katex_error,
                "fallback_declared": isinstance(fallback, dict),
                "asset": str(asset_path) if asset_path else None,
                "asset_exists": asset_ok,
                "asset_sha256_matches": hash_ok,
                "html_fallback_present": html_ok,
            }
        )
    complete = all(
        item["asset_exists"]
        and item["asset_sha256_matches"]
        and item["html_fallback_present"]
        for item in residuals
    )
    metrics = validation.get("metrics")
    metrics = metrics if isinstance(metrics, dict) else {}
    return {
        "schema_version": "falconest-formula-visual-fallback-coverage-1.0",
        "status": "PASS_DISPLAY_RESIDUAL_FALLBACK_COVERAGE" if complete else "NEEDS_REVIEW",
        "created_at": datetime.now(UTC).isoformat(),
        "run_dir": str(run_dir),
        "display_formula_residual_blocks": len(residuals),
        "katex_failed_blocks": len(katex_failures),
        "structural_or_renderability_risk_blocks": sum(
            1
            for block in document.get("blocks", [])
            if isinstance(block, dict)
            and block.get("type") == "formula"
            and formula_renderability_risks(str(block.get("latex") or ""))
        ),
        "display_formula_fallback_blocks": sum(
            1
            for item in residuals
            if item["asset_exists"]
            and item["asset_sha256_matches"]
            and item["html_fallback_present"]
        ),
        "display_formula_fallback_coverage": (
            sum(
                1
                for item in residuals
                if item["asset_exists"]
                and item["asset_sha256_matches"]
                and item["html_fallback_present"]
            )
            / len(residuals)
            if residuals
            else 1.0
        ),
        "residuals": residuals,
        "validation_formula_count": metrics.get("formula_count"),
        "validation_katex_failures": metrics.get("katex_failures"),
        "score_eligible": False,
        "claim_boundary": (
            "This audit proves only that display-formula blocks with a structural "
            "or KaTeX renderability failure have an integrity-checked source-PDF "
            "visual fallback in HTML. It does not prove LaTeX semantics, "
            "inline-formula coverage, "
            "Human Gold accuracy, or a new runtime measurement."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.run_dir)
    args.output.resolve().write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
