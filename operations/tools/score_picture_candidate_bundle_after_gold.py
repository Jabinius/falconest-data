#!/usr/bin/env python3
"""Score frozen picture candidates only after independently verified Human Gold.

Visible text receives an automatic character-error diagnostic. Description and
fact fields receive lexical diagnostics only; they are intentionally not called
semantic accuracy. Provider selection remains disabled until blinded human
candidate judgments exist.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(text.split())


def levenshtein(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(
                min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (a != b))
            )
        previous = current
    return previous[-1]


def char_error_rate(reference: str, candidate: str) -> float:
    if not reference:
        return 0.0 if not candidate else 1.0
    return levenshtein(reference, candidate) / len(reference)


def token_f1(reference: str, candidate: str) -> float:
    ref = normalize(reference).split()
    pred = normalize(candidate).split()
    if not ref and not pred:
        return 1.0
    if not ref or not pred:
        return 0.0
    remaining: dict[str, int] = {}
    for token in ref:
        remaining[token] = remaining.get(token, 0) + 1
    overlap = 0
    for token in pred:
        if remaining.get(token, 0):
            remaining[token] -= 1
            overlap += 1
    precision = overlap / len(pred)
    recall = overlap / len(ref)
    return 2 * precision * recall / (precision + recall) if overlap else 0.0


def stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def candidate_text(candidate: dict[str, Any], roles: set[str] | None = None) -> str:
    values = []
    for output in candidate.get("outputs", []):
        if roles is None or str(output.get("role")) in roles:
            value = output.get("text_or_structure")
            if value not in (None, "", [], {}):
                values.append(stringify(value))
    return "\n".join(values)


def validate_inputs(
    manifest_path: Path,
    bundle_path: Path,
    gold_path: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    manifest = read_json(manifest_path)
    bundle = read_json(bundle_path)
    gold = read_json(gold_path)
    if bundle.get("schema_version") != "2.0":
        raise ValueError("unsupported candidate bundle schema")
    if (
        bundle.get("score_eligible") is not False
        or bundle.get("promoted") is not False
        or bundle.get("automatic_selection_performed") is not False
        or bundle.get("gold_or_review_content_loaded") is not False
    ):
        raise ValueError("candidate bundle provenance guard failed")
    if (
        gold.get("status") != "VERIFIED"
        or gold.get("human_verified") is not True
        or gold.get("score_eligible") is not True
        or gold.get("unresolved_items")
    ):
        raise ValueError("Gold is incomplete or not independently verified")
    counts = gold.get("counts", {})
    if not (
        int(counts.get("expected") or 0)
        == int(counts.get("verified") or -1)
        == len(gold.get("items", []))
        and int(counts.get("unresolved") or 0) == 0
    ):
        raise ValueError("Gold counts are inconsistent")
    if gold.get("candidate_sha256") != sha256_file(manifest_path):
        raise ValueError("Gold candidate manifest hash mismatch")

    manifest_items = {str(item["id"]): item for item in manifest.get("items", [])}
    bundle_items = {str(item["id"]): item for item in bundle.get("items", [])}
    gold_items = {str(item["id"]): item for item in gold.get("items", [])}
    if (
        len(manifest_items) != len(manifest.get("items", []))
        or len(bundle_items) != len(bundle.get("items", []))
        or len(gold_items) != len(gold.get("items", []))
        or set(manifest_items) != set(bundle_items)
        or set(manifest_items) != set(gold_items)
    ):
        raise ValueError("manifest, bundle, and Gold item coverage mismatch")
    for item_id, source in manifest_items.items():
        digest = str(source.get("visual", {}).get("sha256") or "")
        if str(bundle_items[item_id].get("image_sha256") or "") != digest:
            raise ValueError(f"bundle image hash mismatch for {item_id}")
        gold_visual = str(gold_items[item_id].get("visual", {}).get("sha256") or "")
        if gold_visual != digest:
            raise ValueError(f"Gold image hash mismatch for {item_id}")
        if gold_items[item_id].get("axis") != "image_semantics":
            raise ValueError(f"Gold axis mismatch for {item_id}")
    return manifest, bundle, gold


def score(manifest_path: Path, bundle_path: Path, gold_path: Path) -> dict[str, Any]:
    manifest_path = manifest_path.resolve()
    bundle_path = bundle_path.resolve()
    gold_path = gold_path.resolve()
    _, bundle, gold = validate_inputs(manifest_path, bundle_path, gold_path)
    gold_index = {str(item["id"]): item for item in gold["items"]}
    provider_names = [
        str(candidate["provider"])
        for candidate in bundle["items"][0].get("candidates", [])
    ]
    if len(provider_names) != len(set(provider_names)) or not provider_names:
        raise ValueError("candidate providers are missing or duplicated")

    per_provider: dict[str, list[dict[str, Any]]] = {name: [] for name in provider_names}
    for bundle_item in bundle["items"]:
        item_id = str(bundle_item["id"])
        gold_value = gold_index[item_id].get("gold")
        if not isinstance(gold_value, dict):
            raise ValueError(f"image Gold must be an object for {item_id}")
        candidates = {
            str(value["provider"]): value for value in bundle_item.get("candidates", [])
        }
        if set(candidates) != set(provider_names):
            raise ValueError(f"provider coverage mismatch for {item_id}")
        gold_visible = normalize(gold_value.get("visible_text"))
        gold_description = normalize(gold_value.get("literal_description"))
        gold_facts = [normalize(fact) for fact in gold_value.get("facts", []) if normalize(fact)]
        for provider in provider_names:
            candidate = candidates[provider]
            visible = normalize(candidate_text(candidate, {"visible_text"}))
            description = normalize(candidate_text(candidate, {"caption"}))
            all_text = normalize(candidate_text(candidate))
            matched_facts = sum(fact in all_text for fact in gold_facts)
            per_provider[provider].append(
                {
                    "id": item_id,
                    "visible_text_exact": visible == gold_visible,
                    "visible_text_cer": char_error_rate(gold_visible, visible),
                    "description_token_f1_diagnostic": token_f1(
                        gold_description, description
                    ),
                    "literal_fact_string_matches": matched_facts,
                    "literal_fact_count": len(gold_facts),
                    "candidate_has_any_output": bool(all_text),
                }
            )

    providers = []
    for provider, items in per_provider.items():
        fact_total = sum(item["literal_fact_count"] for item in items)
        providers.append(
            {
                "provider": provider,
                "items": len(items),
                "items_with_any_output": sum(item["candidate_has_any_output"] for item in items),
                "visible_text_exact_items": sum(item["visible_text_exact"] for item in items),
                "mean_visible_text_cer": sum(item["visible_text_cer"] for item in items) / len(items),
                "mean_description_token_f1_diagnostic": sum(
                    item["description_token_f1_diagnostic"] for item in items
                )
                / len(items),
                "literal_fact_string_coverage_diagnostic": (
                    sum(item["literal_fact_string_matches"] for item in items) / fact_total
                    if fact_total
                    else None
                ),
                "semantic_accuracy_score": None,
                "human_candidate_judgment_required": True,
                "item_diagnostics": items,
            }
        )

    return {
        "schema_version": "falconest-picture-candidate-post-gold-diagnostic-1.0",
        "status": "POST_GOLD_DIAGNOSTICS_COMPLETE_HUMAN_CANDIDATE_JUDGMENT_REQUIRED",
        "created_at": datetime.now(UTC).isoformat(),
        "manifest": {"path": str(manifest_path), "sha256": sha256_file(manifest_path)},
        "bundle": {"path": str(bundle_path), "sha256": sha256_file(bundle_path)},
        "gold": {"path": str(gold_path), "sha256": sha256_file(gold_path)},
        "items": len(bundle["items"]),
        "providers": providers,
        "semantic_accuracy_score": None,
        "automatic_provider_selection_performed": False,
        "score_eligible_for_full_image_semantics": False,
        "claim_boundary": (
            "Visible-text CER is an automatic transcription diagnostic. Description token F1 "
            "and literal fact-string coverage are lexical diagnostics, not semantic accuracy. "
            "No provider may be selected until blinded human candidate judgments are complete."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite score report: {args.output}")
    report = score(args.manifest, args.bundle, args.gold)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], "items": report["items"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
