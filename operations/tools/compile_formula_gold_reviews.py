from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = (
    ROOT
    / "benchmarks"
    / "gold-candidates"
    / "linear-algebra-formula-failures-5p-20260803.json"
)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_review(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("schema_version") != "1.0":
        raise ValueError(f"{path}: unsupported review schema")
    if value.get("review_type") != "INDEPENDENT_FORMULA_TRANSCRIPTION":
        raise ValueError(f"{path}: unsupported review type")
    reviewer = str(value.get("reviewer") or "").strip()
    if not reviewer:
        raise ValueError(f"{path}: reviewer is required")
    items = value.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError(f"{path}: items are required")
    ids = [str(item.get("id") or "") for item in items]
    if any(not item_id for item_id in ids) or len(ids) != len(set(ids)):
        raise ValueError(f"{path}: item ids must be non-empty and unique")
    for item in items:
        decision = item.get("decision")
        transcription = str(item.get("transcription") or "").strip()
        if decision not in {"VERIFIED", "UNCERTAIN"}:
            raise ValueError(f"{path}: invalid decision for {item.get('id')}")
        if decision == "VERIFIED" and not transcription:
            raise ValueError(f"{path}: verified item {item.get('id')} has no transcription")
    return value


def compile_reviews(candidate_path: Path, review_paths: list[Path]) -> dict[str, Any]:
    if len(review_paths) < 2:
        raise ValueError("at least two independent review files are required")
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    candidate_hash = sha256_file(candidate_path)
    expected_ids = [str(item["id"]) for item in candidate.get("items", [])]
    reviews = [load_review(path) for path in review_paths]
    reviewers = [str(review["reviewer"]).strip() for review in reviews]
    if len(reviewers) != len(set(reviewers)):
        raise ValueError("reviewers must be distinct")
    for path, review in zip(review_paths, reviews, strict=True):
        if review.get("candidate_sha256") != candidate_hash:
            raise ValueError(f"{path}: candidate manifest hash mismatch")
        if review.get("source_sha256") != candidate.get("source_sha256"):
            raise ValueError(f"{path}: source PDF hash mismatch")
        if review.get("diagnostic_pdf_sha256") != candidate.get(
            "diagnostic_pdf_sha256"
        ):
            raise ValueError(f"{path}: diagnostic PDF hash mismatch")
        actual_ids = [str(item["id"]) for item in review["items"]]
        if actual_ids != expected_ids:
            raise ValueError(f"{path}: review item order or coverage mismatch")

    compiled_items = []
    for item_id in expected_ids:
        observations = []
        for review in reviews:
            item = next(value for value in review["items"] if value["id"] == item_id)
            observations.append(
                {
                    "reviewer": review["reviewer"],
                    "decision": item["decision"],
                    "transcription": str(item.get("transcription") or "").strip(),
                }
            )
        verified = all(item["decision"] == "VERIFIED" for item in observations)
        transcriptions = {item["transcription"] for item in observations}
        consensus = verified and len(transcriptions) == 1
        compiled_items.append(
            {
                "id": item_id,
                "status": "CONSENSUS" if consensus else "NEEDS_ADJUDICATION",
                "transcription": next(iter(transcriptions)) if consensus else None,
                "observations": observations,
            }
        )

    resolved = sum(item["status"] == "CONSENSUS" for item in compiled_items)
    complete = resolved == len(compiled_items)
    return {
        "schema_version": "1.0",
        "status": "HUMAN_VERIFIED_CONSENSUS" if complete else "NEEDS_ADJUDICATION",
        "created_at": datetime.now(UTC).isoformat(),
        "candidate_manifest": str(candidate_path),
        "candidate_sha256": candidate_hash,
        "source_pdf": candidate["source_pdf"],
        "source_sha256": candidate["source_sha256"],
        "diagnostic_pdf": candidate["diagnostic_pdf"],
        "diagnostic_pdf_sha256": candidate["diagnostic_pdf_sha256"],
        "reviewers": reviewers,
        "review_count": len(reviews),
        "resolved_items": resolved,
        "total_items": len(compiled_items),
        "human_verified": complete,
        "score_eligible": complete,
        "holdout": False,
        "items": compiled_items,
        "claim_boundary": (
            "Exact agreement by at least two distinct independent reviewers is required. "
            "Any uncertainty or transcription difference remains non-scoreable pending "
            "separate adjudication. This development set is not a holdout."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile independent formula Gold reviews.")
    parser.add_argument("reviews", type=Path, nargs="+")
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compile_reviews(
        args.candidates.resolve(), [path.resolve() for path in args.reviews]
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("status", "resolved_items", "total_items", "score_eligible")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
