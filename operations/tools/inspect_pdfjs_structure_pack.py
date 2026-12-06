from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from inventory_local_pdf_samples import _inspect


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACK_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "pdfjs-structure-v1"
REPORT_PATH = PROJECT_ROOT / "benchmarks" / "reports" / "pdfjs-structure-pack-v1-20260804.json"


def _root_flags(path: Path) -> dict[str, bool]:
    reader = PdfReader(str(path), strict=False)
    root: Any = reader.trailer["/Root"]
    root = root.get_object() if hasattr(root, "get_object") else root
    acroform = root.get("/AcroForm")
    if hasattr(acroform, "get_object"):
        acroform = acroform.get_object()
    return {
        "has_acroform": bool(acroform),
        "has_xfa": bool(acroform and acroform.get("/XFA")),
        "has_struct_tree": bool(root.get("/StructTreeRoot")),
    }


def main() -> int:
    manifest = json.loads((PACK_ROOT / "manifest.json").read_text(encoding="utf-8"))
    documents: list[dict[str, Any]] = []
    for sample in manifest["samples"]:
        path = PACK_ROOT / sample["filename"]
        item = _inspect(path, "external-structure-compatibility", PROJECT_ROOT)
        if item["status"] == "INSPECTED":
            item["catalog_features"] = sample["features"]
            item["root_flags"] = _root_flags(path)
        documents.append(item)

    inspected = [item for item in documents if item["status"] == "INSPECTED"]
    annotation_subtypes: set[str] = set()
    for item in inspected:
        annotation_subtypes.update(item["annotation_subtypes"])
    confirmed = {
        "pdf_parseable_documents": len(inspected),
        "pages": sum(item["pages"] for item in inspected),
        "documents_with_annotations": sum(item["annotation_count"] > 0 for item in inspected),
        "annotation_subtypes": sorted(annotation_subtypes),
        "documents_with_acroform": sum(item["root_flags"]["has_acroform"] for item in inspected),
        "form_fields": sum(item["form_fields"] for item in inspected),
        "documents_with_xfa": sum(item["root_flags"]["has_xfa"] for item in inspected),
        "documents_with_structure_tree": sum(
            item["root_flags"]["has_struct_tree"] for item in inspected
        ),
        "documents_with_rotation": sum(
            any(key != "0" for key in item["rotations"]) for item in inspected
        ),
        "arabic_characters_extracted": sum(
            item["script_counts"]["arabic"] for item in inspected
        ),
    }
    report = {
        "schema_version": "pdfjs-structure-pack-inspection-v1",
        "status": "INSPECTED_NON_SCORING_COMPATIBILITY_PACK",
        "source_manifest": str((PACK_ROOT / "manifest.json").relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "summary": confirmed,
        "documents": documents,
        "unmeasured": [
            "semantic text/formula/table/image accuracy",
            "visual equivalence before page rendering review",
            "copy/paste correctness before browser interaction testing",
            "field behavior and JavaScript actions before interactive testing",
            "digital signature preservation",
        ],
        "claim_boundary": (
            "The pack expands structural compatibility coverage only. Catalog labels are not "
            "treated as detected ground truth, and these documents do not increase semantic Gold counts."
        ),
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(confirmed, ensure_ascii=False))
    return 0 if len(inspected) == manifest["sample_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
