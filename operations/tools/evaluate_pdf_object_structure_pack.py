from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pipeline.normalize.pdf_object_layer import extract_pdf_object_layer


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACK_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "pdfjs-structure-v1"
REPORT_PATH = (
    PROJECT_ROOT / "benchmarks" / "reports" / "pdf-object-structure-pack-baseline-20260804.json"
)
TRUTH_REPORT_PATH = (
    PROJECT_ROOT / "benchmarks" / "reports" / "pdfjs-structure-pack-v1-20260804.json"
)


def canonical_truth(item: dict[str, object]) -> dict[str, object]:
    subtypes = dict(item.get("annotation_subtypes") or {})
    return {
        "pages": int(item.get("pages") or 0),
        "annotations": int(item.get("annotation_count") or 0),
        "annotation_subtypes": subtypes,
        "widgets": int(subtypes.get("/Widget") or 0),
        "canonical_fields": int(item.get("form_fields") or 0),
        "has_acroform": bool(item.get("root_flags", {}).get("has_acroform")),
        "has_xfa": bool(item.get("root_flags", {}).get("has_xfa")),
        "has_structure_tree": bool(
            item.get("root_flags", {}).get("has_struct_tree")
        ),
    }


def main() -> int:
    manifest = json.loads((PACK_ROOT / "manifest.json").read_text(encoding="utf-8"))
    truth_report = json.loads(TRUTH_REPORT_PATH.read_text(encoding="utf-8"))
    truth_by_name = {
        Path(item["path"]).name: item for item in truth_report["documents"]
    }
    documents: list[dict[str, Any]] = []
    for sample in manifest["samples"]:
        path = PACK_ROOT / sample["filename"]
        truth = canonical_truth(truth_by_name[sample["filename"]])
        observed = extract_pdf_object_layer(path)
        pages = observed.get("pages") or []
        observed_summary = observed.get("summary") or {}
        documents.append(
            {
                "filename": sample["filename"],
                "catalog_features": sample["features"],
                "status": observed.get("status"),
                "truth": truth,
                "observed": {
                    "pages": int(observed_summary.get("pages") or 0),
                    "links": int(observed_summary.get("links") or 0),
                    "form_fields": int(observed_summary.get("form_fields") or 0),
                    "generic_annotations": sum(
                        len(page.get("annotations") or []) for page in pages
                    ),
                    "structure_tree_preserved": bool(
                        observed.get("document_structure", {}).get(
                            "structure_tree_present"
                        )
                    ),
                    "xfa_preserved": bool(
                        observed.get("acroform", {}).get("xfa_present")
                    ),
                },
                "error": observed.get("error"),
            }
        )

    completed = [item for item in documents if item["status"] == "COMPLETED"]
    truth_annotations = sum(item["truth"]["annotations"] for item in documents)
    truth_non_widget_annotations = sum(
        item["truth"]["annotations"] - item["truth"]["widgets"]
        for item in documents
    )
    observed_generic_annotations = sum(
        item["observed"]["generic_annotations"] for item in documents
    )
    truth_fields = sum(item["truth"]["canonical_fields"] for item in documents)
    observed_fields = sum(item["observed"]["form_fields"] for item in documents)
    report = {
        "schema_version": "pdf-object-structure-baseline-v1",
        "status": "BASELINE_MEASURED_NOT_PROMOTED",
        "summary": {
            "documents": len(documents),
            "completed": len(completed),
            "truth_annotations": truth_annotations,
            "truth_non_widget_annotations": truth_non_widget_annotations,
            "observed_generic_annotations": observed_generic_annotations,
            "generic_annotation_recall": (
                observed_generic_annotations / truth_non_widget_annotations
                if truth_non_widget_annotations
                else None
            ),
            "truth_canonical_fields": truth_fields,
            "observed_widget_fields": observed_fields,
            "field_count_ratio": observed_fields / truth_fields if truth_fields else None,
            "truth_xfa_documents": sum(item["truth"]["has_xfa"] for item in documents),
            "observed_xfa_documents": sum(
                item["observed"]["xfa_preserved"] for item in documents
            ),
            "truth_structure_tree_documents": sum(
                item["truth"]["has_structure_tree"] for item in documents
            ),
            "observed_structure_tree_documents": sum(
                item["observed"]["structure_tree_preserved"] for item in documents
            ),
        },
        "documents": documents,
        "metric_limits": [
            "Canonical fields and page widgets are different representations, so field_count_ratio is diagnostic only.",
            "Object presence is not visual, semantic, interaction, or copy/paste correctness.",
            "This compatibility pack is non-scoring and adds no semantic Gold.",
        ],
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0 if len(completed) == len(documents) else 1


if __name__ == "__main__":
    raise SystemExit(main())
