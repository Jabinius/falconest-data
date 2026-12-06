from __future__ import annotations

import hashlib
import json
import urllib.request
from datetime import UTC, datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PDFJS_COMMIT = "b4ba666b0c917b56acc05d3305e53958ee8c11de"
OUTPUT_ROOT = PROJECT_ROOT / "benchmarks" / "external" / "pdfjs-structure-v1"

# These samples test PDF container/rendering compatibility. They are not semantic Gold.
SAMPLES = {
    "annotation-tx.pdf": ["annotation", "text-annotation"],
    "annotation-highlight.pdf": ["annotation", "highlight"],
    "annotation-fileattachment.pdf": ["annotation", "file-attachment"],
    "annotation-text-widget.pdf": ["form", "widget", "text-field"],
    "annotation-choice-widget.pdf": ["form", "widget", "choice-field"],
    "annotation-button-widget.pdf": ["form", "widget", "button-field"],
    "prefilled_f1040.pdf": ["form", "prefilled", "tax-form"],
    "xfa_filled_imm1344e.pdf": ["form", "xfa", "prefilled"],
    "fields_order.pdf": ["form", "field-order"],
    "tagged_stamp.pdf": ["tagged-pdf", "annotation", "stamp"],
    "file_pdfjs_form.pdf": ["form", "field-actions"],
    "copy_paste_ligatures.pdf": ["text", "copy-paste", "ligature"],
    "ArabicCIDTrueType.pdf": ["text", "arabic", "rtl"],
    "vertical.pdf": ["text", "vertical-writing"],
    "rotated_ink.pdf": ["annotation", "ink", "rotation"],
    "tracemonkey_with_annotations.pdf": ["annotation", "longer-document"],
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "falconest-local-eval"})
    with urllib.request.urlopen(request, timeout=45) as response:
        target.write_bytes(response.read())


def main() -> None:
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    raw_root = f"https://raw.githubusercontent.com/mozilla/pdf.js/{PDFJS_COMMIT}"
    records: list[dict[str, object]] = []

    for filename, features in SAMPLES.items():
        target = OUTPUT_ROOT / filename
        url = f"{raw_root}/test/pdfs/{filename}"
        download(url, target)
        header = target.read_bytes()[:5]
        if header != b"%PDF-":
            raise RuntimeError(f"Downloaded file is not a PDF: {filename}")
        records.append(
            {
                "filename": filename,
                "features": features,
                "bytes": target.stat().st_size,
                "sha256": sha256(target),
                "source_url": url,
            }
        )

    license_path = OUTPUT_ROOT / "PDFJS-LICENSE"
    license_url = f"{raw_root}/LICENSE"
    download(license_url, license_path)

    manifest = {
        "schema_version": "pdfjs-structure-pack-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "source": {
            "repository": "https://github.com/mozilla/pdf.js",
            "commit": PDFJS_COMMIT,
            "license": "Apache-2.0",
            "license_file": license_path.name,
            "license_sha256": sha256(license_path),
        },
        "evaluation_scope": {
            "purpose": "PDF structure, rendering, extraction and copy-behavior compatibility",
            "semantic_gold": False,
            "scoring_status": "candidate-only/non-scoring",
            "prohibited_claim": "Must not be counted as semantic accuracy or 100% recognition evidence.",
        },
        "sample_count": len(records),
        "samples": records,
    }
    (OUTPUT_ROOT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"output": str(OUTPUT_ROOT), "samples": len(records)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
