from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGION = ROOT / "benchmarks/gold-candidates/structure-candidates-40-20260805.json"
DEFAULT_IMAGE = ROOT / "benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json"
DEFAULT_FORMULA = ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/manifest.json"
DEFAULT_OUTPUT = ROOT / "benchmarks/reports/human-gold-readiness-v1-20260805.json"


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT)).replace("\\", "/")


def summarize(region_path: Path, image_path: Path, formula_path: Path) -> dict[str, Any]:
    region_path = region_path.resolve()
    image_path = image_path.resolve()
    formula_path = formula_path.resolve()
    region = _read(region_path)
    image = _read(image_path)
    formula = _read(formula_path)

    region_ids = {str(item["id"]) for item in region["items"]}
    image_ids = {str(item["id"]) for item in image["items"]}
    formula_ids = {str(item["job_id"]) for item in formula["items"]}
    overlap = region_ids & image_ids
    axes = {
        "formula": len(formula_ids),
        "table": int(region.get("axis_counts", {}).get("table") or 0),
        "reading_order": int(region.get("axis_counts", {}).get("reading_order") or 0),
        "image_semantics": len(image_ids),
    }
    unique_items = len(region_ids | image_ids) + len(formula_ids)
    all_non_scoreable = all(
        not bool(value.get("score_eligible")) for value in (region, image, formula)
    )
    all_not_holdout = all(not bool(value.get("holdout")) for value in (region, image, formula))
    region_workbench = (
        ROOT / "benchmarks/gold-candidates/structure-review-40-20260805.html"
        if region_path.name == "structure-candidates-40-20260805.json"
        else ROOT / "benchmarks/gold-candidates/region-gold-review.html"
    )
    infrastructure = {
        "formula_review_workbench": ROOT / "benchmarks/gold-candidates/composite-dev100-formula-blind-review-v1-20260804/review.html",
        "region_review_workbench": region_workbench,
        "image_review_workbench": ROOT / "benchmarks/gold-candidates/image-semantics-review-20-20260804.html",
        "formula_adjudicator": ROOT / "scripts/adjudicate_formula_multi_expert_reviews.py",
        "region_adjudicator": ROOT / "scripts/adjudicate_region_gold_reviews.py",
        "picture_post_gold_diagnostic": ROOT / "scripts/score_picture_candidate_bundle_after_gold.py",
    }
    evidence = {
        name: {
            "path": _relative(path),
            "exists": path.is_file(),
            "sha256": _sha(path) if path.is_file() else None,
        }
        for name, path in infrastructure.items()
    }
    ready = all(item["exists"] for item in evidence.values())
    return {
        "schema_version": "falconest-human-gold-readiness-1.1",
        "status": "INFRASTRUCTURE_READY_HUMAN_REVIEWS_PENDING" if ready else "INFRASTRUCTURE_INCOMPLETE",
        "created_at": datetime.now(UTC).isoformat(),
        "queues": 3,
        "unique_items": unique_items,
        "axis_counts": axes,
        "duplicate_image_items_removed_from_total": len(overlap),
        "review_policy": {
            "independent_reviewers_required": 2,
            "distinct_adjudicator_required_on_disagreement": True,
            "model_vote_can_replace_human_gold": False,
            "whole_queue_score_eligible_if_any_unresolved": False,
        },
        "progress": {
            "human_verified_items": 0,
            "score_eligible_items": 0,
            "remaining_items": unique_items,
        },
        "infrastructure_ready": ready,
        "human_action_required": True,
        "holdout": False,
        "all_inputs_non_scoreable": all_non_scoreable,
        "all_inputs_not_holdout": all_not_holdout,
        "manifests": [
            {"path": _relative(path), "sha256": _sha(path)}
            for path in (formula_path, region_path, image_path)
        ],
        "evidence": evidence,
        "claim_boundary": (
            "The review and third-reviewer adjudication infrastructure is executable, but no "
            "human item is verified yet. These are development queues, not a frozen holdout; "
            "zero items are score-eligible and model agreement cannot create Gold."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize strict Human Gold review readiness.")
    parser.add_argument("--region", type=Path, default=DEFAULT_REGION)
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE)
    parser.add_argument("--formula", type=Path, default=DEFAULT_FORMULA)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = summarize(args.region, args.image, args.formula)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({
        "output": str(args.output),
        "status": result["status"],
        "unique_items": result["unique_items"],
        "score_eligible_items": result["progress"]["score_eligible_items"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
