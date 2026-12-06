from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build(native_pdf: Path, scan_case: Path, output: Path, pairs: int) -> dict[str, Any]:
    scan_pdf = scan_case / "source.pdf"
    scan_manifest_path = scan_case / "manifest.json"
    scan_manifest = _read(scan_manifest_path)
    native_reader = PdfReader(str(native_pdf))
    scan_reader = PdfReader(str(scan_pdf))
    if pairs <= 0 or pairs > min(len(native_reader.pages), len(scan_reader.pages)):
        raise ValueError("pairs exceeds available pages")

    output.mkdir(parents=True, exist_ok=True)
    output_pdf = output / "source.pdf"
    writer = PdfWriter()
    pages: list[dict[str, Any]] = []
    for index in range(pairs):
        native_page = native_reader.pages[index]
        scan_page = scan_reader.pages[index]
        writer.add_page(native_page)
        native_text = native_page.extract_text() or ""
        pages.append(
            {
                "page": index * 2 + 1,
                "kind": "native",
                "source_page": index + 1,
                "native_text": native_text,
                "native_text_sha256": hashlib.sha256(
                    native_text.encode("utf-8")
                ).hexdigest(),
                "anchor_scope": "source-derived coverage anchor, not semantic Gold",
            }
        )
        writer.add_page(scan_page)
        scan_metadata = dict(scan_manifest["pages"][index])
        scan_metadata["page"] = index * 2 + 2
        scan_metadata["kind"] = "scan"
        scan_metadata["source_xfund_page"] = index + 1
        pages.append(scan_metadata)
    writer.add_metadata(
        {
            "/Title": "Falconest mixed native and scan development case",
            "/Subject": "Alternating native Strang and raster XFUND pages",
        }
    )
    with output_pdf.open("wb") as handle:
        writer.write(handle)

    manifest = {
        "schema_version": "mixed-native-scan-dev-v1",
        "status": "DEVELOPMENT_CASE_BUILT_NOT_HOLDOUT",
        "created_at": datetime.now(UTC).isoformat(),
        "selection": {
            "rule": (
                "interleave the first N pages of each source in source order; "
                "no converter score or difficulty used"
            ),
            "pairs": pairs,
            "pages": pairs * 2,
            "native_pages": pairs,
            "scan_pages": pairs,
            "gold_used_to_select": False,
            "difficulty_used_to_select": False,
        },
        "sources": {
            "native_pdf": {
                "path": str(native_pdf.resolve()),
                "sha256": _sha(native_pdf),
                "selected_pages": list(range(1, pairs + 1)),
            },
            "scan_case_manifest": {
                "path": str(scan_manifest_path.resolve()),
                "sha256": _sha(scan_manifest_path),
                "source_pdf_sha256": _sha(scan_pdf),
                "selected_pages": list(range(1, pairs + 1)),
            },
        },
        "source_pdf": "source.pdf",
        "source_pdf_sha256": _sha(output_pdf),
        "source_pdf_bytes": output_pdf.stat().st_size,
        "pages": pages,
        "evaluation_scope": {
            "scan_pages": "official XFUND annotated text spans",
            "native_pages": "source-derived text coverage anchors",
            "not_gold": [
                "complete reading order",
                "table topology",
                "font or style identity",
                "formula semantics",
                "image semantics",
                "cross-page continuity",
            ],
        },
        "holdout": False,
        "full_richtext_score_eligible": False,
        "claim_boundary": (
            "This case tests routing and omission on alternating page types. Native text is "
            "a source coverage anchor, not human semantic Gold; XFUND annotations cover only "
            "annotated spans."
        ),
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--native-pdf", required=True, type=Path)
    parser.add_argument("--scan-case", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pairs", type=int, default=10)
    args = parser.parse_args()
    manifest = build(
        args.native_pdf.resolve(),
        args.scan_case.resolve(),
        args.output.resolve(),
        args.pairs,
    )
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "pages": manifest["selection"]["pages"],
                "sha256": manifest["source_pdf_sha256"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
