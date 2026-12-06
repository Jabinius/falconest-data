from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


DEFAULT_REVISION = "aa1ee96d106dbe53d0ae59474d75c6e6d9b53fec"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_rank(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest(), 16)


def _page_features(page: dict[str, Any]) -> set[str]:
    page_info = page["page_info"]
    attrs = page_info["page_attribute"]
    categories = Counter(
        item["category_type"]
        for item in page.get("layout_dets", [])
        if not item.get("ignore", False)
    )
    features = {
        f"source:{attrs.get('data_source', 'unknown')}",
        f"language:{attrs.get('language', 'unknown')}",
        f"layout:{attrs.get('layout', 'unknown')}",
        f"subset:{attrs.get('subset', 'unknown')}",
    }
    for value in attrs.get("special_issue", []):
        if value and value != "None":
            features.add(f"special:{value}")
    for category in categories:
        features.add(f"category:{category}")
    formula_count = (
        categories["equation_isolated"]
        + categories["equation_semantic"]
        + categories["equation_explanation"]
    )
    table_count = categories["table"]
    figure_count = categories["figure"]
    block_count = sum(categories.values())
    if formula_count:
        features.add("content:formula")
    if table_count:
        features.add("content:table")
    if figure_count:
        features.add("content:figure")
    if formula_count and table_count:
        features.add("content:formula-and-table")
    if formula_count >= 8:
        features.add("content:formula-dense")
    if table_count >= 3:
        features.add("content:table-dense")
    if block_count >= 30:
        features.add("content:block-dense")
    if len(categories) >= 8:
        features.add("content:category-diverse")
    return features


def _targets() -> dict[str, int]:
    return {
        "source:book": 8,
        "source:PPT2PDF": 8,
        "source:academic_literature": 8,
        "source:exam_paper": 8,
        "source:colorful_textbook": 8,
        "source:newspaper": 8,
        "source:magazine": 8,
        "source:research_report": 8,
        "source:note": 8,
        "source:historical_document": 5,
        "language:simplified_chinese": 30,
        "language:english": 30,
        "language:en_ch_mixed": 16,
        "language:traditional_chinese": 8,
        "language:other": 2,
        "layout:single_column": 25,
        "layout:other_layout": 18,
        "layout:double_column": 12,
        "layout:1andmore_column": 12,
        "layout:three_column": 8,
        "subset:equation_hard": 18,
        "subset:layout_hard": 18,
        "subset:table_hard": 18,
        "special:handwriting": 2,
        "special:fuzzy_scan": 8,
        "special:geometric_deformation": 5,
        "special:transparent_pages": 5,
        "special:text_L-shaped_wrap": 3,
        "special:text_O-shaped_wrap": 1,
        "special:table_with_formula": 10,
        "special:table_with_img": 8,
        "special:table_span": 15,
        "special:watermark": 8,
        "special:with_watermark": 8,
        "special:colorful_backgroud": 10,
        "content:formula": 35,
        "content:table": 35,
        "content:figure": 30,
        "content:formula-and-table": 12,
        "content:formula-dense": 10,
        "content:table-dense": 10,
        "content:block-dense": 12,
        "content:category-diverse": 25,
    }


def _select(
    pages: list[dict[str, Any]],
    feature_sets: list[set[str]],
    count: int,
    targets: dict[str, int],
) -> list[int]:
    availability = Counter(
        feature for features in feature_sets for feature in features
    )
    impossible = {
        feature: (target, availability[feature])
        for feature, target in targets.items()
        if availability[feature] < target
    }
    if impossible:
        raise ValueError(f"Unreachable quotas: {impossible}")

    selected: list[int] = []
    selected_set: set[int] = set()
    coverage: Counter[str] = Counter()
    while len(selected) < count:
        unmet = {
            feature: target - coverage[feature]
            for feature, target in targets.items()
            if coverage[feature] < target
        }
        best: tuple[float, int, int] | None = None
        best_index: int | None = None
        for index, features in enumerate(feature_sets):
            if index in selected_set:
                continue
            benefit = 0.0
            for feature in features:
                if feature not in unmet:
                    continue
                rarity = 1.0 / max(1, availability[feature])
                urgency = unmet[feature] / targets[feature]
                benefit += 1.0 + 100.0 * rarity + urgency
            complexity = sum(
                feature.startswith(("content:", "special:"))
                for feature in features
            )
            image_path = str(pages[index]["page_info"]["image_path"])
            rank = (benefit, complexity, -_stable_rank(image_path))
            if best is None or rank > best:
                best = rank
                best_index = index
        if best_index is None:
            raise RuntimeError("No selectable OmniDocBench pages remain.")
        selected.append(best_index)
        selected_set.add(best_index)
        coverage.update(feature_sets[best_index])

    missing = {
        feature: target - coverage[feature]
        for feature, target in targets.items()
        if coverage[feature] < target
    }
    if missing:
        raise RuntimeError(
            "The requested subset size cannot satisfy all quotas with greedy "
            f"selection: {missing}"
        )
    return selected


def _holdout_targets(
    selected_features: list[set[str]], holdout_count: int
) -> dict[str, int]:
    coverage = Counter(
        feature for features in selected_features for feature in features
    )
    if holdout_count != 50:
        ratio = holdout_count / len(selected_features)
        return {
            feature: min(value, max(1, round(value * ratio * 0.75)))
            for feature, value in coverage.items()
            if feature.startswith(
                ("source:", "language:", "layout:", "subset:", "content:")
            )
            and value >= 2
        }
    desired = {
        "source:book": 3,
        "source:PPT2PDF": 3,
        "source:academic_literature": 3,
        "source:exam_paper": 3,
        "source:colorful_textbook": 3,
        "source:newspaper": 3,
        "source:magazine": 3,
        "source:research_report": 3,
        "source:note": 3,
        "source:historical_document": 2,
        "language:simplified_chinese": 12,
        "language:english": 12,
        "language:en_ch_mixed": 6,
        "language:traditional_chinese": 3,
        "language:other": 1,
        "layout:single_column": 10,
        "layout:other_layout": 7,
        "layout:double_column": 5,
        "layout:1andmore_column": 5,
        "layout:three_column": 3,
        "subset:v1.5": 18,
        "subset:equation_hard": 6,
        "subset:layout_hard": 6,
        "subset:table_hard": 6,
        "content:formula": 12,
        "content:table": 12,
        "content:figure": 10,
        "content:formula-and-table": 4,
        "content:formula-dense": 3,
        "content:table-dense": 3,
        "content:block-dense": 4,
        "content:category-diverse": 8,
        "special:handwriting": 1,
        "special:fuzzy_scan": 3,
        "special:geometric_deformation": 2,
        "special:table_with_formula": 3,
        "special:table_with_img": 2,
        "special:table_span": 5,
    }
    return {
        feature: min(target, coverage[feature])
        for feature, target in desired.items()
        if coverage[feature]
    }


def _repair_holdout_split(
    feature_sets: list[set[str]],
    holdout_indices: set[int],
    targets: dict[str, int],
) -> set[int]:
    total = Counter(feature for features in feature_sets for feature in features)
    dual_features = {
        feature
        for feature, count in total.items()
        if count >= 2
        and feature.startswith(
            ("source:", "language:", "layout:", "subset:", "content:", "special:")
        )
    }

    def holdout_coverage(indices: set[int]) -> Counter[str]:
        return Counter(
            feature for index in indices for feature in feature_sets[index]
        )

    for _ in range(len(dual_features) * 2):
        coverage = holdout_coverage(holdout_indices)
        problem = next(
            (
                feature
                for feature in sorted(dual_features)
                if coverage[feature] == 0
                or total[feature] - coverage[feature] == 0
            ),
            None,
        )
        if problem is None:
            return holdout_indices

        move_to_holdout = coverage[problem] == 0
        if move_to_holdout:
            add_candidates = [
                index
                for index, features in enumerate(feature_sets)
                if index not in holdout_indices and problem in features
            ]
            remove_candidates = [
                index
                for index in holdout_indices
                if problem not in feature_sets[index]
            ]
        else:
            add_candidates = [
                index
                for index in range(len(feature_sets))
                if index not in holdout_indices and problem not in feature_sets[index]
            ]
            remove_candidates = [
                index
                for index in holdout_indices
                if problem in feature_sets[index]
            ]

        best: tuple[int, int, int] | None = None
        best_swap: tuple[int, int] | None = None
        for add_index in add_candidates:
            for remove_index in remove_candidates:
                candidate = set(holdout_indices)
                candidate.remove(remove_index)
                candidate.add(add_index)
                candidate_coverage = holdout_coverage(candidate)
                if any(
                    candidate_coverage[feature] < target
                    for feature, target in targets.items()
                ):
                    continue
                if candidate_coverage[problem] == 0:
                    continue
                if total[problem] - candidate_coverage[problem] == 0:
                    continue
                retained = sum(
                    min(candidate_coverage[feature], target)
                    for feature, target in targets.items()
                )
                diversity = len(candidate_coverage)
                rank = (
                    retained,
                    diversity,
                    -_stable_rank(f"{add_index}:{remove_index}"),
                )
                if best is None or rank > best:
                    best = rank
                    best_swap = (add_index, remove_index)
        if best_swap is None:
            raise RuntimeError(
                f"Unable to place feature {problem!r} in both splits without "
                "breaking holdout quotas."
            )
        add_index, remove_index = best_swap
        holdout_indices.remove(remove_index)
        holdout_indices.add(add_index)
    raise RuntimeError("Split repair did not converge.")


def _stats(items: list[dict[str, Any]]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for item in items:
        counter.update(item["features"])
    return dict(sorted(counter.items()))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a deterministic stratified OmniDocBench subset."
    )
    parser.add_argument("dataset_json", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--dev-count", type=int, default=70)
    parser.add_argument("--revision", default=DEFAULT_REVISION)
    args = parser.parse_args()
    if not 0 < args.dev_count < args.count:
        parser.error("--dev-count must be between 1 and --count - 1")

    pages = json.loads(args.dataset_json.read_text(encoding="utf-8"))
    if not isinstance(pages, list):
        raise TypeError("OmniDocBench root must be a JSON list.")
    feature_sets = [_page_features(page) for page in pages]
    selected_indices = _select(pages, feature_sets, args.count, _targets())

    selected_pages = [pages[index] for index in selected_indices]
    selected_features = [feature_sets[index] for index in selected_indices]
    holdout_count = args.count - args.dev_count
    holdout_targets = _holdout_targets(selected_features, holdout_count)
    holdout_local_indices = set(
        _select(
            selected_pages,
            selected_features,
            holdout_count,
            holdout_targets,
        )
    )
    holdout_local_indices = _repair_holdout_split(
        selected_features,
        holdout_local_indices,
        holdout_targets,
    )

    items: list[dict[str, Any]] = []
    for local_index, source_index in enumerate(selected_indices):
        page = pages[source_index]
        page_info = page["page_info"]
        image_path = str(page_info["image_path"])
        split = "holdout" if local_index in holdout_local_indices else "dev"
        items.append(
            {
                "id": Path(image_path).stem,
                "source_index": source_index,
                "split": split,
                "image_path": f"images/{image_path}",
                "pdf_path": f"pdf_pages/{Path(image_path).stem}.pdf",
                "width": page_info["width"],
                "height": page_info["height"],
                "page_attribute": page_info["page_attribute"],
                "features": sorted(feature_sets[source_index]),
            }
        )
    items.sort(key=lambda item: (item["split"], item["id"]))
    dev_items = [item for item in items if item["split"] == "dev"]
    holdout_items = [item for item in items if item["split"] == "holdout"]
    holdout_ids = "\n".join(item["id"] for item in holdout_items) + "\n"
    manifest = {
        "schema_version": "1.0",
        "dataset": {
            "name": "opendatalab/OmniDocBench",
            "release": "v1.7",
            "revision": args.revision,
            "annotation_sha256": _sha256(args.dataset_json),
            "license_note": (
                "Research-only dataset terms; do not redistribute or use this "
                "subset as a commercial corpus."
            ),
            "source": "https://huggingface.co/datasets/opendatalab/OmniDocBench",
        },
        "selection": {
            "algorithm": "deterministic weighted multi-label quota cover",
            "split_policy": (
                "quota-balanced 70/50 split; every important feature with at "
                "least two selected pages is represented in both splits"
            ),
            "count": args.count,
            "dev_count": len(dev_items),
            "holdout_count": len(holdout_items),
            "holdout_ids_sha256": hashlib.sha256(
                holdout_ids.encode("utf-8")
            ).hexdigest(),
            "targets": _targets(),
        },
        "coverage": {
            "all": _stats(items),
            "dev": _stats(dev_items),
            "holdout": _stats(holdout_items),
        },
        "items": items,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "count": len(items),
                "dev": len(dev_items),
                "holdout": len(holdout_items),
                "holdout_ids_sha256": manifest["selection"][
                    "holdout_ids_sha256"
                ],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
