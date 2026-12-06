from __future__ import annotations

import json
import hashlib
import re
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUN_ROOT = PROJECT_ROOT / "benchmarks" / "runs" / "pdfjs-structure-native-v1-20260804"
REPORT_PATH = (
    PROJECT_ROOT / "benchmarks" / "reports" / "pdfjs-native-object-fallback-v1-20260804.json"
)
RUN_NAMES = [
    "pdfjs-native-v2-annotation-tx",
    "pdfjs-native-v2-prefilled_f1040",
    "pdfjs-native-v2-ArabicCIDTrueType",
    "pdfjs-native-v2-tagged_stamp",
]


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def main() -> int:
    documents: list[dict[str, Any]] = []
    for name in RUN_NAMES:
        run_dir = RUN_ROOT / name
        run = read_json(run_dir / "run.json")
        document = read_json(run_dir / "document.json")
        html = (run_dir / "document.html").read_text(encoding="utf-8")
        blocks = document.get("blocks") or []
        object_layer = document.get("pdf_object_layer") or {}
        annotation_blocks = [
            item for item in blocks if item.get("semantic_role") == "pdf_annotation"
        ]
        form_blocks = [
            item for item in blocks if item.get("semantic_role") == "form_field"
        ]
        facsimile = document.get("facsimile") or {}
        facsimile_pages = facsimile.get("pages") or []
        facsimile_hash_failures: list[int] = []
        for item in facsimile_pages:
            asset = run_dir / "raw" / str(item.get("source_asset") or "")
            if not asset.is_file() or hashlib.sha256(asset.read_bytes()).hexdigest() != str(
                item.get("png_sha256") or ""
            ):
                facsimile_hash_failures.append(int(item.get("page") or 0))
        missing_block_nodes = [
            str(item.get("id"))
            for item in blocks
            if html.count(f'data-block-id="{item.get("id")}"') != 1
        ]
        missing_annotation_text = [
            str(item.get("text") or "")
            for item in annotation_blocks
            if str(item.get("text") or "") not in html
        ]
        documents.append(
            {
                "run_id": name,
                "source": document.get("source", {}).get("file_name"),
                "status": run.get("status"),
                "elapsed_seconds": float(run.get("elapsed_seconds") or 0),
                "blocks": len(blocks),
                "annotation_blocks": len(annotation_blocks),
                "form_field_blocks": len(form_blocks),
                "canonical_form_fields": int(
                    object_layer.get("canonical_form_fields") or 0
                ),
                "xfa_present": bool(
                    object_layer.get("acroform", {}).get("xfa_present")
                ),
                "structure_tree_present": bool(
                    object_layer.get("document_structure", {}).get(
                        "structure_tree_present"
                    )
                ),
                "html_block_nodes": len(
                    re.findall(r'data-block-id="[^"]+"', html)
                ),
                "html_form_inputs": len(re.findall(r"<input\b", html)),
                "html_copy_buttons": len(
                    re.findall(r'class="block-copy"', html)
                ),
                "expected_facsimile_pages": int(
                    document.get("source", {}).get("page_count") or 0
                ),
                "facsimile_pages": len(facsimile_pages),
                "html_facsimile_images": len(
                    re.findall(r"data-facsimile-page=", html)
                ),
                "facsimile_hash_failures": facsimile_hash_failures,
                "replacement_characters": html.count("\ufffd"),
                "missing_block_nodes": missing_block_nodes,
                "missing_annotation_text": missing_annotation_text,
            }
        )

    summary = {
        "documents": len(documents),
        "completed": sum(item["status"] == "COMPLETED" for item in documents),
        "elapsed_seconds": round(sum(item["elapsed_seconds"] for item in documents), 3),
        "blocks": sum(item["blocks"] for item in documents),
        "annotation_blocks": sum(item["annotation_blocks"] for item in documents),
        "form_field_blocks": sum(item["form_field_blocks"] for item in documents),
        "html_form_inputs": sum(item["html_form_inputs"] for item in documents),
        "facsimile_pages": sum(item["facsimile_pages"] for item in documents),
        "replacement_characters": sum(
            item["replacement_characters"] for item in documents
        ),
    }
    gates = {
        "all_runs_completed": summary["completed"] == summary["documents"],
        "every_block_has_one_html_node": all(
            not item["missing_block_nodes"] for item in documents
        ),
        "every_textual_annotation_represented": all(
            not item["missing_annotation_text"] for item in documents
        ),
        "every_form_block_has_input": all(
            item["form_field_blocks"] == item["html_form_inputs"]
            for item in documents
        ),
        "every_block_has_copy_control": all(
            item["blocks"] == item["html_copy_buttons"] for item in documents
        ),
        "no_unicode_replacement_characters": summary["replacement_characters"] == 0,
        "every_source_page_has_verified_facsimile": all(
            item["expected_facsimile_pages"] == item["facsimile_pages"]
            == item["html_facsimile_images"]
            and not item["facsimile_hash_failures"]
            for item in documents
        ),
    }
    report = {
        "schema_version": "pdfjs-native-object-fallback-report-v1",
        "status": "PASSED_STATIC_STRUCTURE_GATES_NOT_PROMOTED"
        if all(gates.values())
        else "FAILED_STATIC_STRUCTURE_GATES",
        "comparison": {
            "opendataloader_prefilled_f1040": "FAILED_XREF_LOOP",
            "native_pdf_object_prefilled_f1040": next(
                item["status"]
                for item in documents
                if item["source"] == "prefilled_f1040.pdf"
            ),
            "interpretation": (
                "The native object path closes a parser-completion gap; it does not prove "
                "better semantic or visual accuracy."
            ),
        },
        "summary": summary,
        "gates": gates,
        "documents": documents,
        "unmeasured": [
            "annotation appearance and geometry equivalence",
            "interactive form behavior and JavaScript actions",
            "XFA rendering semantics",
            "structure-tree reading semantics",
            "browser clipboard round-trip",
            "semantic transcription accuracy",
        ],
        "claim_boundary": (
            "Static HTML/JSON structure gates on four development samples only. "
            "No semantic Gold was added and the candidate is not promoted."
        ),
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"status": report["status"], **summary, "gates": gates}, ensure_ascii=False))
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
