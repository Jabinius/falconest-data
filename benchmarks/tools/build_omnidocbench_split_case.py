from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8", errors="strict"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build(manifest_path: Path, split: str, output_dir: Path) -> dict[str, Any]:
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite case: {output_dir}")
    manifest = _read_json(manifest_path)
    items = [item for item in manifest["items"] if item.get("split") == split]
    expected = 50 if split == "holdout" else 70
    if len(items) != expected:
        raise ValueError(f"Expected {expected} {split} items, found {len(items)}")

    output_dir.mkdir(parents=True)
    output_pdf = output_dir / "source.pdf"
    writer = PdfWriter()
    pages: list[dict[str, Any]] = []
    for output_page, item in enumerate(items, start=1):
        source = (manifest_path.parent / str(item["pdf_path"])).resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        reader = PdfReader(str(source), strict=True)
        if len(reader.pages) != 1:
            raise ValueError(f"Expected a one-page source: {source}")
        writer.add_page(reader.pages[0])
        pages.append(
            {
                "output_page": output_page,
                "id": item["id"],
                "source_index": item["source_index"],
                "source": source.relative_to(manifest_path.parent).as_posix(),
                "source_sha256": _sha256(source),
                "prediction_name": Path(str(item["image_path"]))
                .with_suffix(".md")
                .name,
            }
        )
    with output_pdf.open("wb") as stream:
        writer.write(stream)

    case = {
        "schema_version": "1.0",
        "status": (
            "FROZEN_HOLDOUT_INPUT_SEALED"
            if split == "holdout"
            else "DEVELOPMENT_FULL_SPLIT_NOT_HOLDOUT"
        ),
        "dataset": manifest["dataset"],
        "split": split,
        "holdout": split == "holdout",
        "gold_opened": False,
        "annotations_accessed": False,
        "score_eligible": False,
        "source_pdf": str(output_pdf.resolve()),
        "source_pdf_sha256": _sha256(output_pdf),
        "page_count": len(pages),
        "selection_manifest": str(manifest_path.resolve()),
        "selection_manifest_sha256": _sha256(manifest_path),
        "selected_items_canonical_sha256": _canonical_sha256(items),
        "pages": pages,
        "created_at": datetime.now(UTC).isoformat(),
        "claim_boundary": (
            "This file seals input identity and page order only. No annotation "
            "or Gold content was read while constructing the PDF. Score eligibility "
            "starts only after strategy and predictions are independently sealed."
        ),
    }
    (output_dir / "case.json").write_text(
        json.dumps(case, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return case


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--split", required=True, choices=("dev", "holdout"))
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    case = build(args.manifest.resolve(), args.split, args.output_dir.resolve())
    print(
        json.dumps(
            {
                "status": case["status"],
                "split": case["split"],
                "page_count": case["page_count"],
                "source_pdf_sha256": case["source_pdf_sha256"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
