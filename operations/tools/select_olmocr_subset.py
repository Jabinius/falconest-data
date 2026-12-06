from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


DEFAULT_REVISION = "54a96a6fb6a2bd3b297e59869491db4d3625b711"
DATASET_ID = "allenai/olmOCR-bench"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_rank(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest(), 16)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    result = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        1,
    ):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{line_number} is not a JSON object")
        if not isinstance(value.get("pdf"), str):
            raise ValueError(f"{path}:{line_number} has no PDF path")
        result.append(value)
    return result


def select_subset(
    annotation_dir: Path,
    *,
    per_category: int = 3,
    revision: str = DEFAULT_REVISION,
) -> dict[str, Any]:
    if per_category < 2:
        raise ValueError("per_category must be at least 2 for a frozen holdout")
    annotation_files = sorted(annotation_dir.glob("*.jsonl"))
    if not annotation_files:
        raise FileNotFoundError(f"No JSONL annotations in {annotation_dir}")
    items: list[dict[str, Any]] = []
    annotation_inventory = []
    category_summary = {}
    for annotation_path in annotation_files:
        category = annotation_path.stem
        rows = _read_jsonl(annotation_path)
        by_pdf: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_pdf[str(row["pdf"])].append(row)
        candidates = []
        for pdf_path, tests in by_pdf.items():
            types = sorted(
                {
                    str(test.get("type") or "unknown")
                    for test in tests
                    if str(test.get("type") or "") != "baseline"
                }
            )
            type_counts = Counter(
                str(test.get("type") or "unknown") for test in tests
            )
            verified_count = sum(
                str(test.get("checked") or "").lower() == "verified"
                for test in tests
            )
            candidates.append(
                {
                    "pdf": pdf_path,
                    "tests": tests,
                    "types": types,
                    "type_counts": dict(sorted(type_counts.items())),
                    "verified_count": verified_count,
                    "all_verified": verified_count == len(tests),
                }
            )
        if len(candidates) < per_category:
            raise ValueError(
                f"{category} has only {len(candidates)} PDFs, "
                f"cannot select {per_category}"
            )
        selected = []
        covered_types: set[str] = set()
        remaining = list(candidates)
        while len(selected) < per_category:
            best = max(
                remaining,
                key=lambda candidate: (
                    len(set(candidate["types"]) - covered_types),
                    int(candidate["all_verified"]),
                    candidate["verified_count"],
                    min(len(candidate["tests"]), 20),
                    -_stable_rank(f"{category}:{candidate['pdf']}"),
                ),
            )
            remaining.remove(best)
            selected.append(best)
            covered_types.update(best["types"])
        holdout = min(
            selected,
            key=lambda candidate: _stable_rank(
                f"{revision}:{category}:holdout:{candidate['pdf']}"
            ),
        )
        for candidate in selected:
            pdf_path = str(candidate["pdf"])
            item_id = hashlib.sha256(
                f"{category}:{pdf_path}".encode("utf-8")
            ).hexdigest()[:20]
            items.append(
                {
                    "id": item_id,
                    "category": category,
                    "split": "holdout" if candidate is holdout else "dev",
                    "source_path": f"bench_data/pdfs/{pdf_path}",
                    "local_path": f"pdfs/{pdf_path}",
                    "test_count": len(candidate["tests"]),
                    "test_types": candidate["types"],
                    "type_counts": candidate["type_counts"],
                    "verified_test_count": candidate["verified_count"],
                    "all_tests_verified": candidate["all_verified"],
                    "tests": candidate["tests"],
                }
            )
        category_summary[category] = {
            "available_pdfs": len(by_pdf),
            "available_tests": len(rows),
            "selected_pdfs": per_category,
            "selected_tests": sum(len(item["tests"]) for item in selected),
            "selected_test_types": sorted(covered_types),
        }
        annotation_inventory.append(
            {
                "path": annotation_path.name,
                "bytes": annotation_path.stat().st_size,
                "sha256": _sha256(annotation_path),
                "test_count": len(rows),
                "pdf_count": len(by_pdf),
            }
        )
    items.sort(key=lambda item: (item["category"], item["split"], item["id"]))
    holdout_ids = sorted(
        str(item["id"]) for item in items if item["split"] == "holdout"
    )
    holdout_sha = hashlib.sha256(
        ("\n".join(holdout_ids) + "\n").encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": "1.0",
        "dataset": {
            "name": DATASET_ID,
            "revision": revision,
            "source": f"https://huggingface.co/datasets/{DATASET_ID}",
            "transport_mirror": "https://hf-mirror.com",
            "license": "ODC-BY-1.0",
            "license_note": (
                "Research and educational use subject to AI2 Responsible "
                "Use Guidelines."
            ),
        },
        "selection": {
            "algorithm": (
                "deterministic greedy test-type coverage with verified-test "
                "and test-density tie-breaks"
            ),
            "per_category": per_category,
            "count": len(items),
            "dev_count": sum(item["split"] == "dev" for item in items),
            "holdout_count": len(holdout_ids),
            "holdout_ids_sha256": holdout_sha,
            "policy": (
                "Two development PDFs and one frozen holdout PDF per source "
                "category; holdout outputs must not guide implementation."
            ),
        },
        "annotations": annotation_inventory,
        "categories": category_summary,
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Select a deterministic real-PDF subset of olmOCR-bench."
    )
    parser.add_argument("annotation_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-category", type=int, default=3)
    parser.add_argument("--revision", default=DEFAULT_REVISION)
    args = parser.parse_args()
    result = select_subset(
        args.annotation_dir,
        per_category=args.per_category,
        revision=args.revision,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "count": result["selection"]["count"],
                "dev_count": result["selection"]["dev_count"],
                "holdout_count": result["selection"]["holdout_count"],
                "holdout_ids_sha256": result["selection"][
                    "holdout_ids_sha256"
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
