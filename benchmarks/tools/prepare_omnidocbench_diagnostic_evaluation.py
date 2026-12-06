from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from pipeline.export.unified import document_markdown


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(
    run_root: Path,
    case_manifest_path: Path,
    full_ground_truth_path: Path,
    subset_ground_truth_path: Path,
    predictions_root: Path,
    report_path: Path,
) -> dict[str, Any]:
    for path in (subset_ground_truth_path, predictions_root, report_path):
        if path.exists():
            raise FileExistsError(path)
    document_path = run_root / "document.json"
    document = read_json(document_path)
    run_metadata_path = run_root / "run.json"
    run_metadata = read_json(run_metadata_path) if run_metadata_path.is_file() else {}
    case = read_json(case_manifest_path)
    full_ground_truth = read_json(full_ground_truth_path)
    gt_by_stem = {
        Path(str(item["page_info"]["image_path"])).stem: item
        for item in full_ground_truth
    }
    subset: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    predictions_root.mkdir(parents=True)
    blocks = document.get("blocks", [])
    if not isinstance(blocks, list):
        raise TypeError("document.blocks must be a list")
    for page in case["pages"]:
        output_page = int(page["output_page"])
        source_stem = Path(str(page["source"])).stem
        gt_item = gt_by_stem.get(source_stem)
        if gt_item is None:
            raise KeyError(f"Ground truth page not found: {source_stem}")
        subset.append(gt_item)
        image_name = str(gt_item["page_info"]["image_path"])
        prediction_name = Path(image_name).with_suffix(".md").name
        page_blocks = [
            block
            for block in blocks
            if isinstance(block, dict)
            and int(block.get("page") or 0) == output_page
        ]
        page_document = {
            **document,
            "blocks": page_blocks,
            "rendering": {},
        }
        markdown = (
            document_markdown(page_document, run_root / "raw")
            if page_blocks
            else ""
        )
        prediction_path = predictions_root / prediction_name
        prediction_path.write_text(
            markdown,
            encoding="utf-8",
            newline="\n",
        )
        records.append(
            {
                "output_page": output_page,
                "id": page["id"],
                "source_stem": source_stem,
                "image_name": image_name,
                "prediction": str(prediction_path),
                "prediction_sha256": sha256(prediction_path),
                "block_count": len(page_blocks),
                "empty_prediction": not bool(markdown.strip()),
            }
        )
    subset_ground_truth_path.parent.mkdir(parents=True, exist_ok=True)
    subset_ground_truth_path.write_text(
        json.dumps(subset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    report = {
        "schema_version": "1.0",
        "status": (
            "DEVELOPMENT_FULL_SPLIT_PREPARED"
            if case.get("status") == "DEVELOPMENT_FULL_SPLIT_NOT_HOLDOUT"
            else "DEVELOPMENT_DIAGNOSTIC_PREPARED"
        ),
        "framework": run_metadata.get("framework") or document.get("framework"),
        "version": run_metadata.get("version") or document.get("version"),
        "mode": run_metadata.get("mode") or document.get("mode"),
        "run_root": str(run_root),
        "case_manifest": str(case_manifest_path),
        "case_manifest_sha256": sha256(case_manifest_path),
        "full_ground_truth": str(full_ground_truth_path),
        "full_ground_truth_sha256": sha256(full_ground_truth_path),
        "subset_ground_truth": str(subset_ground_truth_path),
        "subset_ground_truth_sha256": sha256(subset_ground_truth_path),
        "predictions_root": str(predictions_root),
        "page_count": len(records),
        "empty_predictions": sum(
            bool(record["empty_prediction"]) for record in records
        ),
        "records": records,
        "score_eligible": False,
        "holdout": False,
        "claim_boundary": (
            str(case.get("claim_boundary") or "")
            + " Official metrics on these development pages diagnose method "
            "capability only and cannot support promotion or estimate holdout "
            "performance."
        ).strip(),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--case-manifest", type=Path, required=True)
    parser.add_argument("--full-ground-truth", type=Path, required=True)
    parser.add_argument("--subset-ground-truth", type=Path, required=True)
    parser.add_argument("--predictions-root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    report = prepare(
        args.run_root.resolve(),
        args.case_manifest.resolve(),
        args.full_ground_truth.resolve(),
        args.subset_ground_truth.resolve(),
        args.predictions_root.resolve(),
        args.report.resolve(),
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "framework": report["framework"],
                "page_count": report["page_count"],
                "empty_predictions": report["empty_predictions"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
