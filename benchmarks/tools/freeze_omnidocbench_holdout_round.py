from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


CANDIDATES = [
    {
        "id": "native-pdf-object-1.0.0-born-digital-safe",
        "framework": "native-pdf-object",
        "version": "1.0.0",
        "mode": "born-digital-safe",
    },
    {
        "id": "opendataloader-pdf-2.5.0-local-fast",
        "framework": "opendataloader-pdf",
        "version": "2.5.0",
        "mode": "local-fast",
    },
    {
        "id": "docling-2.115.0-standard-accurate",
        "framework": "docling",
        "version": "2.115.0",
        "mode": "standard-accurate",
    },
    {
        "id": "mineru-3.4.4-hybrid-high",
        "framework": "mineru",
        "version": "3.4.4",
        "mode": "hybrid-high",
    },
    {
        "id": "resilient-local-pdf-1.5.0-risk-page-fusion",
        "framework": "resilient-local-pdf",
        "version": "1.5.0",
        "mode": "semantic-first-risk-page-fusion",
    },
]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inventory(root: Path, paths: list[Path]) -> list[dict[str, Any]]:
    records = []
    for path in sorted(set(paths)):
        if not path.is_file():
            raise FileNotFoundError(path)
        records.append(
            {
                "path": path.relative_to(root).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    return records


def freeze(root: Path, case_path: Path, output: Path, round_id: str) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite freeze: {output}")
    case = _read_json(case_path)
    if case.get("status") != "FROZEN_HOLDOUT_INPUT_SEALED":
        raise ValueError("Case is not a sealed holdout input")
    if case.get("gold_opened") or case.get("annotations_accessed"):
        raise ValueError("Holdout case records prior Gold access")

    fixed_files = [
        root / "pipeline" / "cli.py",
        root / "pipeline" / "registry.py",
        root / "pipeline" / "protocol.py",
        root / "scripts" / "evaluate_omnidocbench_official.py",
        root / "scripts" / "build_omnidocbench_split_case.py",
        root / "scripts" / "freeze_omnidocbench_holdout_round.py",
        root / "scripts" / "run_omnidocbench_holdout_predictions.py",
        root / "scripts" / "score_omnidocbench_holdout_round.py",
        root / "benchmarks" / "research" / "EXPERIMENT_PROTOCOL.md",
        root / "benchmarks" / "configs" / "omnidocbench-holdout-50-official.yaml",
        root / "frameworks" / "registry.json",
        root / "frameworks" / "docling" / "versions" / "2.115.0" / "model-integrity.json",
        root / "frameworks" / "mineru" / "versions" / "3.4.4" / "model-integrity.json",
        root / "frameworks" / "paddleocr-vl" / "versions" / "3.7.0" / "manifest.json",
    ]
    for folder in (
        root / "pipeline" / "adapters",
        root / "pipeline" / "normalize",
        root / "pipeline" / "export",
        root / "pipeline" / "validation",
    ):
        fixed_files.extend(folder.rglob("*.py"))
    for candidate in CANDIDATES:
        fixed_files.append(
            root
            / "frameworks"
            / candidate["framework"]
            / "versions"
            / candidate["version"]
            / "manifest.json"
        )

    annotation_path = (
        root / "benchmarks" / "external" / "omnidocbench-v1.7" / "OmniDocBench.json"
    )
    if not annotation_path.is_file():
        raise FileNotFoundError(annotation_path)
    annotation_sha = _sha256(annotation_path)  # Bytes only: content is not parsed.
    expected_sha = str(case["dataset"]["annotation_sha256"])
    if annotation_sha != expected_sha:
        raise ValueError("Annotation byte hash differs from the selected release")

    candidates = []
    for item in CANDIDATES:
        candidate = dict(item)
        candidate["timeout_seconds"] = 1800
        candidate["command_template"] = [
            "{python}",
            "-m",
            "pipeline.cli",
            "convert",
            "--framework",
            item["framework"],
            "--version",
            item["version"],
            "--mode",
            item["mode"],
            "--input",
            "{sealed_source_pdf}",
            "--output-root",
            "{round_runs}",
            "--run-id",
            item["id"],
        ]
        candidates.append(candidate)

    freeze_record = {
        "schema_version": "omnidocbench-holdout-freeze-v1",
        "status": "STRATEGY_FROZEN_GOLD_UNOPENED",
        "round_id": round_id,
        "created_at": datetime.now(UTC).isoformat(),
        "case": str(case_path.resolve()),
        "case_sha256": _sha256(case_path),
        "source_pdf": case["source_pdf"],
        "source_pdf_sha256": case["source_pdf_sha256"],
        "page_count": case["page_count"],
        "annotation_file": str(annotation_path.resolve()),
        "annotation_sha256_bytes_only": annotation_sha,
        "annotation_parsed": False,
        "gold_opened": False,
        "candidates": candidates,
        "frozen_files": _inventory(root, fixed_files),
        "evaluation_policy": {
            "all_candidates_frozen_before_gold": True,
            "missing_predictions_evaluated_as_empty": True,
            "failed_pages_retained": True,
            "post_result_tuning_in_same_round": False,
            "official_evaluator_network": "none",
            "promotion_requires_human_gold": True,
        },
        "claim_boundary": (
            "This record freezes methods and implementation before parsing Gold. "
            "Hashing annotation bytes verifies release identity and does not expose "
            "labels. Any frozen-file hash change invalidates this round."
        ),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(freeze_record, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return freeze_record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--round-id", required=True)
    args = parser.parse_args()
    record = freeze(
        args.root.resolve(),
        args.case.resolve(),
        args.output.resolve(),
        args.round_id,
    )
    print(
        json.dumps(
            {
                "status": record["status"],
                "round_id": record["round_id"],
                "page_count": record["page_count"],
                "candidate_count": len(record["candidates"]),
                "frozen_file_count": len(record["frozen_files"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
