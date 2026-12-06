from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = ROOT / "benchmarks/gold-candidates/region-gold-candidates-15-20260803.json"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize(axis: str, value: str) -> Any:
    value = value.strip()
    if axis == "table":
        return re.sub(r"\s+", " ", re.sub(r">\s+<", "><", value)).strip()
    if axis == "reading_order":
        parts = [part for part in re.split(r"[\s,;]+", value) if part]
        if not parts or any(not re.fullmatch(r"[A-Za-z0-9_.:-]+", part) for part in parts):
            raise ValueError("reading-order transcription must be an annotation-id sequence")
        return parts
    if axis == "image_semantics":
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError("image-semantics transcription must be a JSON object")
        description = " ".join(str(parsed.get("literal_description") or "").split())
        facts = sorted({" ".join(str(fact).split()) for fact in parsed.get("facts", []) if str(fact).strip()})
        visible_text = " ".join(str(parsed.get("visible_text") or "").split())
        if not description or not facts:
            raise ValueError("image semantics require literal_description and facts")
        return {"literal_description": description, "facts": facts, "visible_text": visible_text}
    raise ValueError(f"unsupported axis: {axis}")


def load_review(path: Path) -> dict[str, Any]:
    review = json.loads(path.read_text(encoding="utf-8"))
    if review.get("schema_version") != "1.0" or review.get("review_type") != "INDEPENDENT_REGION_GOLD_REVIEW":
        raise ValueError(f"{path}: unsupported review schema/type")
    if not str(review.get("reviewer") or "").strip():
        raise ValueError(f"{path}: reviewer is required")
    if not isinstance(review.get("items"), list) or not review["items"]:
        raise ValueError(f"{path}: items are required")
    return review


def compile_reviews(candidate_path: Path, review_paths: list[Path]) -> dict[str, Any]:
    if len(review_paths) < 2:
        raise ValueError("at least two independent review files are required")
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    candidate_hash = sha256_file(candidate_path)
    expected = [(item["id"], item["axis"]) for item in candidate["items"]]
    reviews = [load_review(path) for path in review_paths]
    reviewers = [str(review["reviewer"]).strip() for review in reviews]
    if len(reviewers) != len(set(reviewers)):
        raise ValueError("reviewers must be distinct")
    for path, review in zip(review_paths, reviews, strict=True):
        if review.get("candidate_sha256") != candidate_hash:
            raise ValueError(f"{path}: candidate manifest hash mismatch")
        if review.get("source_annotation_sha256") != candidate["source_annotation_sha256"]:
            raise ValueError(f"{path}: source annotation hash mismatch")
        actual = [(item.get("id"), item.get("axis")) for item in review["items"]]
        if actual != expected:
            raise ValueError(f"{path}: item order or coverage mismatch")

    compiled = []
    for item_id, axis in expected:
        observations = []
        normalized_values = []
        for review in reviews:
            item = next(value for value in review["items"] if value["id"] == item_id)
            decision = item.get("decision")
            if decision not in {"VERIFIED", "UNCERTAIN"}:
                raise ValueError(f"invalid decision for {item_id}")
            normalized = None
            if decision == "VERIFIED":
                normalized = normalize(axis, str(item.get("transcription") or ""))
                normalized_values.append(normalized)
            observations.append({"reviewer": review["reviewer"], "decision": decision, "normalized": normalized})
        consensus = len(normalized_values) == len(reviews) and all(value == normalized_values[0] for value in normalized_values[1:])
        compiled.append({"id": item_id, "axis": axis, "status": "CONSENSUS" if consensus else "NEEDS_ADJUDICATION", "gold": normalized_values[0] if consensus else None, "observations": observations})

    axis_summary = {}
    for axis in {item["axis"] for item in compiled}:
        axis_items = [item for item in compiled if item["axis"] == axis]
        axis_summary[axis] = {"resolved": sum(item["status"] == "CONSENSUS" for item in axis_items), "total": len(axis_items)}
    resolved = sum(item["status"] == "CONSENSUS" for item in compiled)
    complete = resolved == len(compiled)
    return {
        "schema_version": "1.0",
        "status": "HUMAN_VERIFIED_CONSENSUS" if complete else "NEEDS_ADJUDICATION",
        "created_at": datetime.now(UTC).isoformat(),
        "candidate_manifest": str(candidate_path),
        "candidate_sha256": candidate_hash,
        "source_annotation_sha256": candidate["source_annotation_sha256"],
        "reviewers": reviewers,
        "review_count": len(reviews),
        "resolved_items": resolved,
        "total_items": len(compiled),
        "axis_summary": axis_summary,
        "human_verified": complete,
        "score_eligible": complete,
        "holdout": False,
        "items": compiled,
        "claim_boundary": "Two distinct independent reviewers must agree after axis-specific canonicalization. Any uncertainty or disagreement remains non-scoreable pending separate adjudication. This is development Gold, not holdout.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile independent region Gold reviews.")
    parser.add_argument("reviews", type=Path, nargs="+")
    parser.add_argument("--candidates", type=Path, default=DEFAULT_CANDIDATES)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compile_reviews(args.candidates.resolve(), [path.resolve() for path in args.reviews])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("status", "resolved_items", "total_items", "score_eligible")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
