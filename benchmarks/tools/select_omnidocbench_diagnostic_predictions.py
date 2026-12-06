from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case-manifest", type=Path, required=True)
    parser.add_argument("--full-ground-truth", type=Path, required=True)
    parser.add_argument("--source-predictions", type=Path, required=True)
    parser.add_argument("--subset-ground-truth", type=Path, required=True)
    parser.add_argument("--output-predictions", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    targets = (
        args.subset_ground_truth,
        args.output_predictions,
        args.report,
    )
    if any(path.exists() for path in targets):
        raise FileExistsError("A target already exists.")
    case = read_json(args.case_manifest)
    full_ground_truth = read_json(args.full_ground_truth)
    gt_by_stem = {
        Path(str(item["page_info"]["image_path"])).stem: item
        for item in full_ground_truth
    }
    subset = []
    records = []
    args.output_predictions.mkdir(parents=True)
    for page in case["pages"]:
        stem = Path(str(page["source"])).stem
        item = gt_by_stem.get(stem)
        if item is None:
            raise KeyError(stem)
        subset.append(item)
        prediction_name = Path(
            str(item["page_info"]["image_path"])
        ).with_suffix(".md").name
        source = args.source_predictions / prediction_name
        output = args.output_predictions / prediction_name
        source.read_bytes().decode("utf-8", errors="strict")
        shutil.copyfile(source, output)
        if sha256(source) != sha256(output):
            raise RuntimeError(f"Prediction copy changed bytes: {prediction_name}")
        records.append(
            {
                "id": page["id"],
                "prediction": prediction_name,
                "sha256": sha256(output),
            }
        )
    args.subset_ground_truth.parent.mkdir(parents=True, exist_ok=True)
    args.subset_ground_truth.write_text(
        json.dumps(subset, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    report = {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_DIAGNOSTIC_SELECTED",
        "page_count": len(records),
        "records": records,
        "source_predictions": str(args.source_predictions.resolve()),
        "output_predictions": str(args.output_predictions.resolve()),
        "score_eligible": False,
        "holdout": False,
        "claim_boundary": (
            "Predictions are byte-identical selections from the already "
            "evaluated MinerU dev-70 run. The subset was selected using "
            "development metrics and cannot support promotion."
        ),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
