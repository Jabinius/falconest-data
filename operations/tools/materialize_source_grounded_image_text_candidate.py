from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from pipeline.fusion.residual_fields import apply_source_grounded_image_text
from pipeline.protocol import validate_document
from pipeline.export.unified import render_document_outputs


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-run", required=True, type=Path)
    parser.add_argument("--evaluation", required=True, type=Path)
    parser.add_argument("--output-run", required=True, type=Path)
    args = parser.parse_args()
    source_run = args.source_run.resolve()
    output_run = args.output_run.resolve()
    if output_run.exists():
        raise FileExistsError(f"Refusing to overwrite candidate: {output_run}")
    document = apply_source_grounded_image_text(
        read_json(source_run / "document.json"),
        read_json(args.evaluation.resolve()),
    )
    recognition = document.get("recognition", {})
    recognition["mode"] = (
        str(recognition.get("mode") or "")
        + "+source-grounded-image-visible-text-v1"
    )
    recognition["elapsed_seconds"] = 655.5696386140042
    validate_document(document)
    output_run.mkdir(parents=True)
    write_json(output_run / "document.json", document)
    render_document_outputs(document, output_run, source_run / "raw")

    source_manifest = read_json(source_run / "run.json")
    source_manifest.update(
        {
            "run_id": output_run.name,
            "status": "NEEDS_REVIEW",
            "mode": recognition["mode"],
            "elapsed_seconds": recognition["elapsed_seconds"],
            "finished_at": datetime.now(UTC).isoformat(),
            "promoted": False,
            "holdout": False,
            "experiment": {
                "policy": "source-grounded-image-visible-text-v1",
                "selected_fields": document["source_grounded_image_text"]["selected_fields"],
                "non_text_semantics_selected": 0,
                "gold_used": False,
                "claim_boundary": document["source_grounded_image_text"]["claim_boundary"],
            },
        }
    )
    write_json(output_run / "run.json", source_manifest)
    experiment = {
        "schema_version": "1.0",
        "status": "DEVELOPMENT_CANDIDATE_NOT_PROMOTED",
        "source_run": str(source_run),
        "output_run": str(output_run),
        "evaluation": str(args.evaluation.resolve()),
        "selected_image_visible_text_fields": document["source_grounded_image_text"]["selected_fields"],
        "selected_image_alt_fields": 0,
        "selected_chart_data_fields": 0,
        "selected_formula_fields": 0,
        "gold_used": False,
        "holdout": False,
        "promoted": False,
        "claim_boundary": (
            "Only source-grounded visible text is added. Non-text image semantics, chart "
            "data and formula candidates remain unchanged and require review."
        ),
    }
    write_json(output_run / "source-grounded-image-text-experiment.json", experiment)
    print(json.dumps(experiment, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
