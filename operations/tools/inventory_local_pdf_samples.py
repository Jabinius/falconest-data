from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from pypdf import PdfReader


SCRIPT_PATTERNS = {
    "cjk": re.compile(r"[\u3400-\u9fff]"),
    "arabic": re.compile(r"[\u0600-\u06ff]"),
    "hebrew": re.compile(r"[\u0590-\u05ff]"),
    "cyrillic": re.compile(r"[\u0400-\u04ff]"),
    "devanagari": re.compile(r"[\u0900-\u097f]"),
    "latin": re.compile(r"[A-Za-z]"),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate_paths(root: Path) -> list[tuple[str, Path]]:
    values: list[tuple[str, Path]] = []
    worker_root = root / "data" / "worker"
    if worker_root.is_dir():
        for path in worker_root.rglob("source.pdf"):
            if path.parent.name == "input":
                values.append(("private-worker-development-input", path))
    for path in (root / "benchmarks" / "cases").glob("*/source.pdf"):
        values.append(("benchmark-development-case", path))
    return sorted(values, key=lambda item: str(item[1]).casefold())


def _dereference(value: Any) -> Any:
    try:
        return value.get_object()
    except Exception:
        return value


def _field_inventory(reader: PdfReader) -> tuple[int, int]:
    try:
        fields = reader.get_fields() or {}
    except Exception:
        return 0, 0
    signatures = 0
    for field in fields.values():
        value = _dereference(field)
        if str(value.get("/FT") or "") == "/Sig":
            signatures += 1
    return len(fields), signatures


def _page_features(page: Any) -> dict[str, Any]:
    annotations = Counter()
    for reference in page.get("/Annots") or []:
        value = _dereference(reference)
        annotations[str(value.get("/Subtype") or "unknown")] += 1
    images = 0
    resources = _dereference(page.get("/Resources") or {})
    xobjects = _dereference(resources.get("/XObject") or {})
    for reference in xobjects.values():
        value = _dereference(reference)
        if str(value.get("/Subtype") or "") == "/Image":
            images += 1
    try:
        text = page.extract_text() or ""
    except Exception:
        text = ""
    return {
        "text": text,
        "images": images,
        "annotations": annotations,
        "rotation": int(page.get("/Rotate") or 0) % 360,
        "width": round(float(page.mediabox.width), 3),
        "height": round(float(page.mediabox.height), 3),
    }


def _inspect(path: Path, role: str, root: Path) -> dict[str, Any]:
    digest = _sha256(path)
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                pass
        page_features = [_page_features(page) for page in reader.pages]
        field_count, signature_count = _field_inventory(reader)
        text = "\n".join(item["text"] for item in page_features)
        scripts = {
            name: len(pattern.findall(text))
            for name, pattern in SCRIPT_PATTERNS.items()
        }
        active_scripts = [
            name for name, count in scripts.items() if count >= 8
        ]
        annotations = Counter()
        for item in page_features:
            annotations.update(item["annotations"])
        sizes = {(item["width"], item["height"]) for item in page_features}
        rotations = Counter(str(item["rotation"]) for item in page_features)
        text_pages = sum(bool(item["text"].strip()) for item in page_features)
        image_pages = sum(item["images"] > 0 for item in page_features)
        pages = len(page_features)
        return {
            "status": "INSPECTED",
            "role": role,
            "path": path.relative_to(root).as_posix(),
            "sha256": digest,
            "bytes": path.stat().st_size,
            "pages": pages,
            "long_document_candidate": pages >= 50,
            "text_pages": text_pages,
            "image_pages": image_pages,
            "image_only_pages": sum(
                not item["text"].strip() and item["images"] > 0
                for item in page_features
            ),
            "extracted_characters": len(text),
            "script_counts": scripts,
            "active_scripts": active_scripts,
            "mixed_script": len(active_scripts) >= 2,
            "annotation_count": sum(annotations.values()),
            "annotation_subtypes": dict(sorted(annotations.items())),
            "form_fields": field_count,
            "signature_fields": signature_count,
            "page_size_variants": len(sizes),
            "rotations": dict(sorted(rotations.items())),
            "encrypted": bool(reader.is_encrypted),
            "classification_limits": [
                "script detection does not distinguish Simplified from Traditional Chinese",
                "image presence does not establish image semantics",
                "a long worker input is not assumed to be a complete publication",
                "no worker input is automatically promoted to public Gold",
            ],
        }
    except Exception as exc:
        return {
            "status": "FAILED_INSPECTION",
            "role": role,
            "path": path.relative_to(root).as_posix(),
            "sha256": digest,
            "bytes": path.stat().st_size,
            "error": f"{type(exc).__name__}: {exc}",
        }


def build(root: Path) -> dict[str, Any]:
    raw = [_inspect(path, role, root) for role, path in _candidate_paths(root)]
    by_hash: dict[str, list[dict[str, Any]]] = {}
    for item in raw:
        by_hash.setdefault(str(item["sha256"]), []).append(item)
    unique: list[dict[str, Any]] = []
    for digest, records in sorted(by_hash.items()):
        representative = dict(records[0])
        representative["duplicate_paths"] = [
            item["path"] for item in records[1:]
        ]
        representative["duplicate_count"] = len(records) - 1
        unique.append(representative)
    inspected = [item for item in unique if item["status"] == "INSPECTED"]
    return {
        "schema_version": "1.0",
        "status": "COMPLETED_LOCAL_PRIVATE_AWARE_INVENTORY",
        "scope": {
            "worker_inputs": "private development diagnostics only",
            "benchmark_cases": "existing development cases",
            "public_gold_changed": False,
            "holdout_opened": False,
        },
        "summary": {
            "paths": len(raw),
            "unique_documents": len(unique),
            "duplicates": len(raw) - len(unique),
            "inspection_failures": len(unique) - len(inspected),
            "pages": sum(int(item["pages"]) for item in inspected),
            "long_document_candidates": sum(
                bool(item["long_document_candidate"]) for item in inspected
            ),
            "documents_with_annotations": sum(
                int(item["annotation_count"]) > 0 for item in inspected
            ),
            "documents_with_forms": sum(
                int(item["form_fields"]) > 0 for item in inspected
            ),
            "documents_with_signatures": sum(
                int(item["signature_fields"]) > 0 for item in inspected
            ),
            "mixed_script_documents": sum(
                bool(item["mixed_script"]) for item in inspected
            ),
            "image_only_pages": sum(
                int(item["image_only_pages"]) for item in inspected
            ),
        },
        "documents": unique,
        "claim_boundary": (
            "This inventory proves local file structure and coarse feature "
            "presence only. It does not establish semantic diversity, Gold "
            "quality, source completeness, permission to publish private "
            "worker inputs, or conversion accuracy."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    result = build(root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(result["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
