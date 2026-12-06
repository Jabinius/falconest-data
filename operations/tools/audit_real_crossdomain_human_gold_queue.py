"""Audit the offline readiness of the real cross-domain Human Gold queue.

This is deliberately non-scoring: it proves that the review packet is complete
and untainted, not that any human semantic answer is correct.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


CONTRACT_FIELDS = (
    "visible_text",
    "reading_order",
    "rtl_notes",
    "formulas_latex",
    "tables_markdown",
    "images",
    "layout_notes",
)
LIST_FIELDS = {"reading_order", "formulas_latex", "tables_markdown", "images"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise TypeError(f"JSON object expected: {path}")
    return value


def audit(queue_root: Path) -> dict[str, Any]:
    queue_root = queue_root.resolve()
    manifest_path = queue_root / "manifest.json"
    manifest = _read_json(manifest_path)
    items = manifest.get("items")
    items = items if isinstance(items, list) else []
    item_ids = [str(item.get("id") or "") for item in items if isinstance(item, dict)]
    checks: dict[str, Any] = {}
    checks["manifest_sha256_file_matches"] = (
        (queue_root / "manifest.sha256").read_text(encoding="ascii").strip()
        == _sha256(manifest_path)
        if (queue_root / "manifest.sha256").is_file()
        else False
    )
    checks["status_is_waiting_for_reviewers"] = (
        manifest.get("status") == "AWAITING_TWO_INDEPENDENT_REVIEWERS"
    )
    checks["exactly_24_unique_items"] = len(items) == 24 and len(set(item_ids)) == 24
    checks["independent_page_count_matches"] = (
        manifest.get("independent_page_count") == len(items)
        and manifest.get("derived_page_count") == 0
    )
    checks["review_policy_requires_two_distinct_people"] = (
        manifest.get("review_policy", {}).get("required_independent_reviewers") == 2
        and manifest.get("review_policy", {}).get("reviewer_a_must_not_see_reviewer_b")
        is True
        and manifest.get("review_policy", {}).get("model_vote_can_replace_human") is False
    )
    checks["selection_does_not_use_predictions_or_answers"] = all(
        manifest.get("selection", {}).get(key) is False
        for key in (
            "uses_model_output",
            "uses_framework_score",
            "uses_public_reference_answer",
            "uses_olmocr_tests",
        )
    )
    checks["reserved_asset_overlap_is_zero"] = (
        manifest.get("reserved_asset_audit", {}).get("selected_pdf_overlap") == 0
        and manifest.get("reserved_asset_audit", {}).get("selected_image_overlap") == 0
    )

    asset_results: list[dict[str, Any]] = []
    blank_contracts = 0
    rendered_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            asset_results.append({"id": "", "valid": False, "reason": "item_not_object"})
            continue
        item_id = str(item.get("id") or "")
        rendered = str(item.get("rendered_image") or "")
        asset = (queue_root.parent.parent.parent / rendered).resolve()
        root = queue_root.resolve()
        path_safe = root in asset.parents and asset.is_file()
        expected_hash = str(item.get("rendered_image_sha256") or "")
        actual_hash = _sha256(asset) if path_safe else ""
        contract = item.get("review_contract")
        contract_blank = False
        if isinstance(contract, dict) and set(contract) == set(CONTRACT_FIELDS):
            contract_blank = all(
                contract[field] == ([] if field in LIST_FIELDS else "")
                for field in CONTRACT_FIELDS
            )
        if contract_blank:
            blank_contracts += 1
        asset_results.append(
            {
                "id": item_id,
                "valid": path_safe and expected_hash == actual_hash and contract_blank,
                "asset_exists": path_safe,
                "asset_sha256_matches": bool(expected_hash) and expected_hash == actual_hash,
                "blank_review_contract": contract_blank,
            }
        )
        if item_id:
            rendered_ids.add(item_id)

    checks["all_rendered_assets_hash_match"] = bool(asset_results) and all(
        row["asset_exists"] and row["asset_sha256_matches"] for row in asset_results
    )
    checks["all_review_contracts_are_blank"] = blank_contracts == len(items)
    review_html = queue_root / "review.html"
    html = review_html.read_text(encoding="utf-8", errors="strict") if review_html.is_file() else ""
    checks["review_html_exists"] = review_html.is_file()
    checks["review_html_mentions_every_item"] = bool(item_ids) and all(
        item_id in html for item_id in item_ids
    )
    checks["no_replacement_characters"] = "\ufffd" not in manifest_path.read_text(
        encoding="utf-8-sig", errors="strict"
    ) and "\ufffd" not in html

    ready = all(checks.values())
    return {
        "schema_version": "falconest-real-crossdomain-human-gold-queue-audit-1.0",
        "status": "PASS_QUEUE_READY_AWAITING_REVIEWERS" if ready else "QUEUE_NEEDS_REPAIR",
        "created_at": datetime.now(UTC).isoformat(),
        "queue_root": str(queue_root),
        "items": len(items),
        "asset_files": sum(1 for row in asset_results if row["asset_exists"]),
        "asset_hash_matches": sum(1 for row in asset_results if row["asset_sha256_matches"]),
        "blank_review_contracts": blank_contracts,
        "checks": checks,
        "items_detail": asset_results,
        "human_review": {
            "required_independent_reviewers": 2,
            "valid_reviewer_submissions": 0,
            "distinct_reviewers": 0,
            "human_verified_items": 0,
            "score_eligible_items": 0,
        },
        "score_eligible": False,
        "claim_boundary": (
            "This audit proves only that the offline 24-page packet, image hashes, "
            "blank review contracts and anti-leakage metadata are ready. It does not "
            "create Human Gold, replace two independent reviewers, or score a model."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("queue_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.queue_root)
    args.output.resolve().write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS_QUEUE_READY_AWAITING_REVIEWERS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
