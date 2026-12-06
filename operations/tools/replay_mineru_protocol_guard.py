from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _development_only(path: Path) -> None:
    if "holdout" in str(path.resolve()).lower():
        raise ValueError(f"Refusing to replay a holdout artifact: {path}")


def _record_run_dir(record: dict[str, Any]) -> Path:
    recovery = record.get("recovery")
    if isinstance(recovery, dict) and recovery.get("status") == "COMPLETED":
        value = recovery.get("retry_run_dir")
    else:
        value = record.get("run_dir")
    if not isinstance(value, str) or not value:
        raise ValueError("Completed record has no run directory")
    return Path(value)


def replay(experiment_path: Path, output_path: Path) -> dict[str, Any]:
    _development_only(experiment_path)
    _development_only(output_path)
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite replay report: {output_path}")
    experiment = _read(experiment_path)
    if str(experiment.get("split") or "").lower() != "dev":
        raise ValueError("Protocol replay requires an experiment explicitly marked split=dev")

    records = experiment.get("records")
    if not isinstance(records, list):
        raise ValueError("Experiment records are missing")
    results: list[dict[str, Any]] = []
    total_blocks = 0
    total_images = 0
    guarded_images = 0
    max_alt_length = 0
    max_caption_length = 0
    failures = 0
    started_at = datetime.now(UTC)
    for raw_record in records:
        if not isinstance(raw_record, dict) or raw_record.get("status") != "COMPLETED":
            continue
        record_id = str(raw_record.get("id") or "")
        try:
            run_dir = _record_run_dir(raw_record)
            _development_only(run_dir)
            structured = sorted(run_dir.rglob("*_content_list_v2.json"))
            if len(structured) != 1:
                raise ValueError(
                    f"Expected one content_list_v2 artifact, found {len(structured)}"
                )
            source = Path(str(raw_record.get("source") or ""))
            document = normalize_document(
                source=source,
                framework="mineru",
                version=str(experiment.get("version") or "3.4.4"),
                mode=str(experiment.get("mode") or "hybrid-high"),
                structured_path=structured[0],
                markdown_path=None,
                elapsed_seconds=0.0,
                run_id=f"protocol-replay-{record_id}",
                raw_root=structured[0].parents[2],
            )
            validate_document(document)
            images = [block for block in document["blocks"] if block["type"] == "image"]
            guards = [
                block
                for block in images
                if isinstance(block.get("provenance"), dict)
                and isinstance(
                    block["provenance"].get("image_text_protocol_guard"), dict
                )
            ]
            total_blocks += len(document["blocks"])
            total_images += len(images)
            guarded_images += len(guards)
            for block in images:
                image = block.get("image") or {}
                max_alt_length = max(max_alt_length, len(str(image.get("alt") or "")))
                max_caption_length = max(
                    max_caption_length, len(str(image.get("caption") or ""))
                )
            results.append(
                {
                    "id": record_id,
                    "status": "PASSED",
                    "blocks": len(document["blocks"]),
                    "images": len(images),
                    "guarded_images": len(guards),
                    "structured_sha256": _sha256(structured[0]),
                }
            )
        except Exception as exc:  # keep every development failure visible
            failures += 1
            results.append(
                {"id": record_id, "status": "FAILED", "error": f"{type(exc).__name__}: {exc}"}
            )

    finished_at = datetime.now(UTC)
    report = {
        "schema_version": "1.0",
        "status": "COMPLETED" if failures == 0 else "PARTIAL_FAILURE",
        "split": "dev",
        "frozen_holdout_used": False,
        "gold_loaded": False,
        "experiment": str(experiment_path.resolve()),
        "experiment_sha256": _sha256(experiment_path),
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "elapsed_seconds": (finished_at - started_at).total_seconds(),
        "documents_expected": len(
            [item for item in records if isinstance(item, dict) and item.get("status") == "COMPLETED"]
        ),
        "documents_passed": len([item for item in results if item["status"] == "PASSED"]),
        "documents_failed": failures,
        "blocks": total_blocks,
        "images": total_images,
        "guarded_images": guarded_images,
        "max_alt_length": max_alt_length,
        "max_caption_length": max_caption_length,
        "records": results,
        "promotion_eligible": False,
        "holdout_round1_rescored": False,
        "claim_boundary": (
            "Development-only protocol replay over previously generated MinerU artifacts. "
            "No Gold or holdout content is loaded, no inference is rerun, and protocol validity "
            "does not establish semantic correctness or change any sealed score."
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay current MinerU normalization on development-only raw artifacts."
    )
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = replay(args.experiment, args.output)
    print(json.dumps({key: report[key] for key in (
        "status", "documents_passed", "documents_failed", "blocks", "images",
        "guarded_images", "max_alt_length", "max_caption_length", "elapsed_seconds",
    )}, ensure_ascii=False))
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
