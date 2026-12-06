"""Run a CPU-only RapidOCR raster baseline on the 23-page public gap.

This is a separate direct-image modality.  It produces OmniDocBench-shaped
candidate JSON/Markdown for an optional official evaluator run, but it never
loads annotations or marks the result score-eligible.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def add_runtime_paths(root: Path, rapid_site: Path | None, onnx_site: Path | None) -> None:
    default_rapid = root / "frameworks" / "docling" / "versions" / "2.115.0" / ".venv" / "Lib" / "site-packages"
    default_onnx = root / "frameworks" / "mineru" / "versions" / "3.4.4" / "runtime" / ".venv" / "Lib" / "site-packages"
    for path in (onnx_site or default_onnx, rapid_site or default_rapid):
        resolved = path.resolve()
        if resolved.is_dir() and str(resolved) not in sys.path:
            sys.path.insert(0, str(resolved))


def load_inputs(acquired_report: Path, image_root: Path) -> list[dict[str, Any]]:
    report = json.loads(acquired_report.read_text(encoding="utf-8-sig"))
    records = report.get("records")
    if not isinstance(records, list) or len(records) != 23:
        raise ValueError("expected exactly 23 acquired gap records")
    inputs: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("invalid acquired record")
        filename = Path(str(record.get("image_filename") or "")).name
        path = (image_root / filename).resolve()
        if image_root.resolve() not in path.parents or not path.is_file():
            raise FileNotFoundError(path)
        actual_sha = sha256_file(path)
        if actual_sha != record.get("image_sha256"):
            raise ValueError(f"image SHA-256 mismatch: {filename}")
        inputs.append(
            {
                "id": filename,
                "axis": str(record.get("axis") or "unknown"),
                "path": str(path),
                "sha256": actual_sha,
            }
        )
    return inputs


def flatten_poly(box: Any) -> list[float]:
    values: list[float] = []
    for point in box:
        values.extend(float(value) for value in point)
    return values


def run_page(engine: Any, item: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    result = engine(item["path"])
    elapsed = time.perf_counter() - started
    raw_texts = getattr(result, "txts", None)
    raw_boxes = getattr(result, "boxes", None)
    raw_scores = getattr(result, "scores", None)
    texts = list(raw_texts) if raw_texts is not None else []
    boxes = list(raw_boxes) if raw_boxes is not None else []
    scores = list(raw_scores) if raw_scores is not None else []
    detections: list[dict[str, Any]] = []
    for index, text in enumerate(texts):
        if index >= len(boxes):
            break
        poly = flatten_poly(boxes[index])
        x_values = poly[0::2]
        y_values = poly[1::2]
        detections.append(
            {
                "category_type": "text_block",
                "poly": poly,
                "ignore": False,
                "order": index,
                "anno_id": f"rapidocr_{index}",
                "attribute": {
                    "ocr_score": float(scores[index])
                    if index < len(scores)
                    else None
                },
                "text": str(text),
                "_sort": (min(y_values or [0.0]), min(x_values or [0.0])),
            }
        )
    detections.sort(key=lambda value: value["_sort"])
    for order, detection in enumerate(detections):
        detection["order"] = order
        detection.pop("_sort", None)
    image = getattr(result, "img", None)
    height = int(image.shape[0]) if image is not None else None
    width = int(image.shape[1]) if image is not None else None
    text = "\n\n".join(str(item["text"]) for item in detections).strip()
    return {
        "id": item["id"],
        "axis": item["axis"],
        "sha256": item["sha256"],
        "elapsed_seconds": round(elapsed, 6),
        "detections": detections,
        "text": text,
        "width": width,
        "height": height,
        "replacement_characters": text.count("\ufffd"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--acquired-report", type=Path, required=True)
    parser.add_argument("--image-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--rapidocr-site-packages", type=Path, default=None)
    parser.add_argument("--onnxruntime-site-packages", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    inputs = load_inputs(args.acquired_report.resolve(), args.image_root.resolve())
    output_root = args.output_root.resolve()
    report: dict[str, Any] = {
        "schema_version": "falconest-public-sample-gap-rapidocr-1.0",
        "created_at": datetime.now(UTC).isoformat(),
        "status": "DRY_RUN" if args.dry_run else "PENDING",
        "framework": "RapidOCR",
        "version": "3.9.2",
        "engine": "onnxruntime-cpu",
        "input_modality": "direct_raster_image",
        "input_count": len(inputs),
        "inputs": inputs,
        "output_root": str(output_root),
        "score_eligible": False,
        "gold_used": False,
        "holdout": False,
        "results": [],
        "claim_boundary": (
            "CPU OCR baseline only. It is candidate-only and does not prove formula, "
            "table, image semantics, native-PDF or universal conversion accuracy."
        ),
    }
    if not args.dry_run:
        try:
            add_runtime_paths(root, args.rapidocr_site_packages, args.onnxruntime_site_packages)
            from rapidocr import RapidOCR  # type: ignore

            engine = RapidOCR()
        except Exception as exc:
            report["status"] = "BLOCKED_RAPIDOCR_RUNTIME"
            report["block_reason"] = f"{type(exc).__name__}: {exc}"
        else:
            output_root.mkdir(parents=True, exist_ok=True)
            report["status"] = "RUNNING"
            started_all = time.perf_counter()
            for item in inputs:
                try:
                    result = run_page(engine, item)
                    report["results"].append(result)
                    stem_name = Path(item["id"]).with_suffix(".md").name
                    json_name = Path(item["id"]).with_suffix(".json").name
                    (output_root / stem_name).write_text(
                        result["text"] + "\n", encoding="utf-8", newline="\n"
                    )
                    prediction = {
                        "layout_dets": result["detections"],
                        "page_info": {
                            "page_no": len(report["results"]) - 1,
                            "height": result["height"],
                            "width": result["width"],
                            "image_path": item["id"],
                            "page_attribute": {"source": "public-gap-direct-raster"},
                        },
                        "extra": {"relation": []},
                    }
                    (output_root / json_name).write_text(
                        json.dumps(prediction, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                        newline="\n",
                    )
                except Exception as exc:
                    report["results"].append(
                        {
                            "id": item["id"],
                            "axis": item["axis"],
                            "sha256": item["sha256"],
                            "status": "FAILED",
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )
            report["elapsed_seconds"] = round(time.perf_counter() - started_all, 6)
            report["status"] = (
                "COMPLETED_CANDIDATE_ONLY"
                if len(report["results"]) == len(inputs)
                and all("error" not in value for value in report["results"])
                else "COMPLETED_WITH_FAILURES"
            )
    result_values = report.get("results") or []
    report["output_health"] = {
        "pages_completed": sum("error" not in item for item in result_values),
        "pages_failed": sum("error" in item for item in result_values),
        "nonempty_pages": sum(bool(str(item.get("text") or "").strip()) for item in result_values),
        "detections": sum(len(item.get("detections") or []) for item in result_values),
        "replacement_characters": sum(
            int(item.get("replacement_characters") or 0) for item in result_values
        ),
        "quality_interpretation": "NONE_WITHOUT_HUMAN_GOLD",
    }
    report_path = output_root / "run.json"
    output_root.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {"status": report["status"], "output": str(report_path), "output_health": report["output_health"]},
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] in {"DRY_RUN", "COMPLETED_CANDIDATE_ONLY"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
