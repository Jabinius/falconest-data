from __future__ import annotations

import argparse
import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = ("de", "fr", "it", "pt")
OFFICIAL_RELEASE = "https://github.com/doc-analysis/XFUND/releases/tag/v1.0"
LICENSE = "CC-BY-NC-SA-4.0"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def build(external_root: Path, case_root: Path, per_language: int) -> dict[str, Any]:
    external_root = external_root.resolve()
    case_root = case_root.resolve()
    if case_root.exists():
        raise FileExistsError(f"Refusing to overwrite case: {case_root}")
    assets = case_root / "source-assets"
    assets.mkdir(parents=True)
    selected: list[dict[str, Any]] = []
    official_assets: list[dict[str, Any]] = []
    page_number = 0
    for language in LANGUAGES:
        json_path = external_root / f"{language}.val.json"
        zip_path = external_root / f"{language}.val.zip"
        if not json_path.is_file() or not zip_path.is_file():
            raise FileNotFoundError(f"Missing XFUND asset for {language}")
        official_assets.extend(
            [
                {
                    "name": json_path.name,
                    "bytes": json_path.stat().st_size,
                    "sha256": _sha(json_path),
                },
                {
                    "name": zip_path.name,
                    "bytes": zip_path.stat().st_size,
                    "sha256": _sha(zip_path),
                },
            ]
        )
        annotation = json.loads(json_path.read_text(encoding="utf-8", errors="strict"))
        if annotation.get("lang") != language or annotation.get("split") != "val":
            raise ValueError(f"Unexpected annotation identity: {json_path}")
        documents = annotation.get("documents")
        if not isinstance(documents, list) or len(documents) < per_language:
            raise ValueError(f"Insufficient documents: {json_path}")
        with zipfile.ZipFile(zip_path) as archive:
            if archive.testzip() is not None:
                raise ValueError(f"Corrupt archive: {zip_path}")
            members = set(archive.namelist())
            for document in documents[:per_language]:
                document_id = str(document["id"])
                member = f"{document_id}.jpg"
                if member not in members:
                    raise FileNotFoundError(f"{member} missing from {zip_path}")
                payload = archive.read(member)
                destination = assets / member
                destination.write_bytes(payload)
                with Image.open(io.BytesIO(payload)) as image:
                    image.verify()
                with Image.open(destination) as image:
                    width, height = image.size
                page_number += 1
                selected.append(
                    {
                        "page": page_number,
                        "language": language,
                        "split": "val",
                        "official_document_id": document_id,
                        "official_uid": str(document.get("uid") or ""),
                        "source_asset": f"source-assets/{member}",
                        "source_asset_sha256": hashlib.sha256(payload).hexdigest(),
                        "pixel_width": width,
                        "pixel_height": height,
                        "annotations": document.get("document", []),
                    }
                )

    source_pdf = case_root / "source.pdf"
    page_images = [
        Image.open(case_root / str(record["source_asset"])).convert("RGB")
        for record in selected
    ]
    try:
        page_images[0].save(
            source_pdf,
            format="PDF",
            save_all=True,
            append_images=page_images[1:],
            resolution=200,
            quality=95,
        )
    finally:
        for image in page_images:
            image.close()

    manifest = {
        "schema_version": "xfund-multilingual-forms-dev-v1",
        "status": "DEVELOPMENT_CASE_BUILT_NOT_HOLDOUT",
        "created_at": datetime.now(UTC).isoformat(),
        "source_dataset": {
            "name": "XFUND",
            "release": "v1.0",
            "official_release": OFFICIAL_RELEASE,
            "license": LICENSE,
            "official_assets": official_assets,
        },
        "selection": {
            "languages": list(LANGUAGES),
            "split": "official validation",
            "rule": f"first {per_language} annotation records per language in official JSON order",
            "per_language": per_language,
            "pages": len(selected),
            "gold_used_to_select": False,
            "difficulty_used_to_select": False,
        },
        "source_pdf": "source.pdf",
        "source_pdf_sha256": _sha(source_pdf),
        "source_pdf_bytes": source_pdf.stat().st_size,
        "source_representation": {
            "kind": "raster-images-wrapped-as-pdf",
            "assumed_image_dpi": 200,
            "native_pdf_object_layer_expected": False,
            "claim_boundary": (
                "The wrapper preserves official raster pixels but does not recreate an "
                "original native PDF object layer, fonts, links, forms or tags."
            ),
        },
        "pages": selected,
        "development_gold_scope": [
            "annotated text spans",
            "entity labels",
            "key-value linking relations",
        ],
        "not_gold": [
            "full page reading order",
            "unannotated decorative text",
            "tables and cell topology",
            "font or style identity",
            "native PDF form controls",
            "natural-language image semantics",
        ],
        "holdout": False,
        "score_eligible_for_full_richtext": False,
        "claim_boundary": (
            "This case adds multilingual scanned-form development evidence only. "
            "Official XFUND annotations may score their stated text/entity/link scope; "
            "they cannot prove complete PDF-to-rich-text fidelity."
        ),
    }
    _write_json(case_root / "manifest.json", manifest)
    result = {
        "case": str(case_root),
        "pages": len(selected),
        "languages": list(LANGUAGES),
        "source_pdf_bytes": source_pdf.stat().st_size,
        "source_pdf_sha256": manifest["source_pdf_sha256"],
    }
    print(json.dumps(result, ensure_ascii=False))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--external-root", required=True, type=Path)
    parser.add_argument("--case-root", required=True, type=Path)
    parser.add_argument("--per-language", type=int, default=5)
    args = parser.parse_args()
    build(args.external_root, args.case_root, args.per_language)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
