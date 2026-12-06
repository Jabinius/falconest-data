from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(
    subset_path: Path,
    annotation_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    subset = _read_json(subset_path)
    annotations = _read_json(annotation_path)
    if not isinstance(subset, dict) or not isinstance(annotations, list):
        raise TypeError("Unexpected OmniDocBench manifest or annotation format")
    expected_annotation_hash = str(
        subset["dataset"]["annotation_sha256"]
    )
    actual_annotation_hash = _sha256(annotation_path)
    if actual_annotation_hash != expected_annotation_hash:
        raise ValueError(
            "OmniDocBench annotation hash mismatch: "
            f"expected={expected_annotation_hash}, actual={actual_annotation_hash}"
        )

    dev_items = [
        item for item in subset["items"] if item.get("split") == "dev"
    ]
    expected_count = int(subset["selection"]["dev_count"])
    if len(dev_items) != expected_count:
        raise ValueError(
            f"Development count mismatch: {len(dev_items)} != {expected_count}"
        )
    selected: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    for item in dev_items:
        source_index = int(item["source_index"])
        annotation = annotations[source_index]
        page_info = annotation.get("page_info")
        if not isinstance(page_info, dict):
            raise ValueError(f"page_info missing: {item['id']}")
        annotated_name = Path(str(page_info["image_path"])).name
        manifest_name = Path(str(item["image_path"])).name
        if annotated_name != manifest_name:
            raise ValueError(
                f"Image mapping mismatch for {item['id']}: "
                f"{annotated_name!r} != {manifest_name!r}"
            )
        selected.append(annotation)
        records.append(
            {
                "id": item["id"],
                "source_index": source_index,
                "image_name": manifest_name,
                "pdf_path": item["pdf_path"],
            }
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(selected, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "dataset_revision": subset["dataset"]["revision"],
        "source_annotation_sha256": actual_annotation_hash,
        "subset_manifest_sha256": _sha256(subset_path),
        "split": "dev",
        "page_count": len(selected),
        "output": str(output_path.resolve()),
        "output_sha256": _sha256(output_path),
        "frozen_holdout_included": False,
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Materialize only the frozen-manifest OmniDocBench development "
            "annotations for official evaluation."
        )
    )
    parser.add_argument("subset", type=Path)
    parser.add_argument("annotation", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--audit-output", type=Path)
    args = parser.parse_args()
    result = prepare(
        args.subset.resolve(),
        args.annotation.resolve(),
        args.output.resolve(),
    )
    if args.audit_output is not None:
        args.audit_output.parent.mkdir(parents=True, exist_ok=True)
        args.audit_output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    print(
        json.dumps(
            {
                "status": result["status"],
                "split": result["split"],
                "page_count": result["page_count"],
                "frozen_holdout_included": result[
                    "frozen_holdout_included"
                ],
                "output_sha256": result["output_sha256"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
