from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.export.unified import document_markdown
from pipeline.fusion import fuse_documents
from pipeline.normalize.document import normalize_document
from pipeline.protocol import validate_document


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _complete_records(experiment: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(record["id"]): record
        for record in experiment.get("records", [])
        if isinstance(record, dict) and record.get("status") == "COMPLETED"
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Normalize Infinity-Parser2 output and fuse it with existing "
            "unified documents without consulting benchmark Gold."
        )
    )
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("infinity_experiment", type=Path)
    parser.add_argument("auxiliary_experiment", type=Path)
    parser.add_argument("output_root", type=Path)
    parser.add_argument(
        "--additional-auxiliary",
        dest="additional_auxiliary_experiments",
        type=Path,
        action="append",
        default=[],
        help="Additional independent auxiliary experiment.json (repeatable).",
    )
    parser.add_argument("--match-threshold", type=float, default=0.45)
    parser.add_argument("--consensus-threshold", type=float, default=0.97)
    parser.add_argument(
        "--selection-mode",
        choices=("primary-preserved", "consensus-safe"),
        default="primary-preserved",
        help=(
            "primary-preserved keeps the historical conservative output; "
            "consensus-safe enables strict two-auxiliary text/formula/table "
            "selection and remains unscored until Gold/holdout evaluation"
        ),
    )
    args = parser.parse_args()

    dataset_root = args.dataset_root.resolve()
    output_root = args.output_root.resolve()
    if output_root.exists():
        raise FileExistsError(
            f"Refusing to mix a new experiment with existing output: {output_root}"
        )
    outputs_root = output_root / "outputs"
    documents_root = output_root / "documents"
    outputs_root.mkdir(parents=True)
    documents_root.mkdir(parents=True)

    infinity_experiment = _read_json(args.infinity_experiment.resolve())
    auxiliary_paths = [
        args.auxiliary_experiment,
        *args.additional_auxiliary_experiments,
    ]
    auxiliary_experiments = [
        _read_json(path.resolve()) for path in auxiliary_paths
    ]
    infinity_records = _complete_records(infinity_experiment)
    auxiliary_records = [
        _complete_records(experiment) for experiment in auxiliary_experiments
    ]
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    records: list[dict[str, Any]] = []

    for item_id, infinity_record in infinity_records.items():
        source = Path(str(infinity_record["source"])).resolve()
        structured_path = Path(
            str(infinity_record["structured_output"])
        ).resolve()
        auxiliary_matches = [
            records[item_id]
            for records in auxiliary_records
            if item_id in records
        ]
        record: dict[str, Any] = {
            "id": item_id,
            "category": infinity_record.get("category"),
            "source": str(source),
            "status": "FAILED",
            "error": None,
        }
        try:
            if not auxiliary_matches:
                raise FileNotFoundError("Matching auxiliary record is missing")
            if not source.is_file():
                raise FileNotFoundError(f"Source PDF is missing: {source}")
            if not structured_path.is_file():
                raise FileNotFoundError(
                    f"Infinity structured output is missing: {structured_path}"
                )
            auxiliary_documents = []
            for auxiliary_record in auxiliary_matches:
                auxiliary_document_path = (
                    Path(str(auxiliary_record["run_dir"])).resolve()
                    / "document.json"
                )
                if not auxiliary_document_path.is_file():
                    raise FileNotFoundError(
                        f"Auxiliary unified document is missing: "
                        f"{auxiliary_document_path}"
                    )
                auxiliary_documents.append(_read_json(auxiliary_document_path))

            primary = normalize_document(
                source=source,
                framework="infinity-parser2-flash",
                version=str(infinity_experiment["version"]),
                mode=str(infinity_experiment["mode"]),
                structured_path=structured_path,
                markdown_path=Path(str(infinity_record["output"])).resolve(),
                elapsed_seconds=float(
                    infinity_record.get("elapsed_seconds") or 0.0
                ),
                run_id=f"fusion-primary-{item_id}",
                raw_root=structured_path.parent,
            )
            validate_document(primary)
            for auxiliary in auxiliary_documents:
                validate_document(auxiliary)
            fused = fuse_documents(
                primary,
                auxiliary_documents,
                run_id=f"fusion-{item_id}",
                match_threshold=args.match_threshold,
                consensus_threshold=args.consensus_threshold,
                selection_mode=args.selection_mode,
            )
            validate_document(fused)

            relative_pdf = source.relative_to(dataset_root)
            markdown_path = outputs_root / relative_pdf.with_suffix(".md")
            document_path = documents_root / item_id / "document.json"
            markdown_path.parent.mkdir(parents=True, exist_ok=True)
            markdown_path.write_text(
                document_markdown(fused, structured_path.parent),
                encoding="utf-8",
                newline="\n",
            )
            _write_json(document_path, fused)
            record.update(
                {
                    "status": "COMPLETED",
                    "output": str(markdown_path),
                    "document": str(document_path),
                    "fusion": fused["fusion"],
                }
            )
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        records.append(record)

    completed = [record for record in records if record["status"] == "COMPLETED"]
    result = {
        "schema_version": "1.0",
        "status": (
            "COMPLETED"
            if len(completed) == len(records) and records
            else "PARTIAL_FAILURE"
        ),
        "framework": "falconest-fusion",
        "version": "1.0",
        "mode": "infinity-primary-mineru-audit",
        "policy": {
            "gold_used_for_decisions": False,
            "primary_preserved_on_disagreement": True,
            "unmatched_auxiliary_candidates_suppressed": True,
            "match_threshold": args.match_threshold,
            "consensus_threshold": args.consensus_threshold,
            "selection_mode": args.selection_mode,
            "safe_consensus_is_unscored": args.selection_mode == "consensus-safe",
        },
        "inputs": {
            "infinity_experiment": str(args.infinity_experiment.resolve()),
            "auxiliary_experiments": [
                str(path.resolve()) for path in auxiliary_paths
            ],
        },
        "expected_documents": len(infinity_records),
        "completed_documents": len(completed),
        "failed_documents": len(records) - len(completed),
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "summary": {
            "consensus_count": sum(
                int(record["fusion"]["consensus_count"])
                for record in completed
            ),
            "conflict_count": sum(
                int(record["fusion"]["conflict_count"])
                for record in completed
            ),
            "candidate_only_count": sum(
                int(record["fusion"]["candidate_only_count"])
                for record in completed
            ),
            "reading_order_conflict_count": sum(
                len(record["fusion"]["reading_order_conflicts"])
                for record in completed
            ),
            "documents_requiring_review": sum(
                bool(record["fusion"]["requires_review"])
                for record in completed
            ),
        },
        "records": records,
    }
    _write_json(output_root / "experiment.json", result)
    print(json.dumps(result["summary"], ensure_ascii=False))
    if result["status"] != "COMPLETED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
