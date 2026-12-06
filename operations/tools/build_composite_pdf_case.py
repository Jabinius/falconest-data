from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

from pipeline.util import sha256_file


ROOT = Path(__file__).resolve().parents[2]


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def build(spec_path: Path, output_dir: Path) -> dict[str, Any]:
    spec_path = spec_path.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite composite case: {output_dir}")
    spec = read_json(spec_path)
    if spec.get("holdout") is not False or spec.get("gold_used") is not False:
        raise ValueError("Composite development case must explicitly set holdout=false and gold_used=false")
    writer = PdfWriter()
    page_map: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    for part in spec.get("parts", []):
        if not isinstance(part, dict):
            raise ValueError("parts must contain objects")
        source = (ROOT / str(part.get("path") or "")).resolve()
        if not source.is_file() or ROOT not in source.parents:
            raise FileNotFoundError(source)
        reader = PdfReader(str(source))
        start = int(part.get("page_start") or 1)
        end = int(part.get("page_end") or len(reader.pages))
        if start < 1 or end < start or end > len(reader.pages):
            raise ValueError(f"Invalid page range {start}-{end} for {source}")
        source_hash = sha256_file(source)
        sources.append(
            {
                "label": part.get("label"),
                "domain": part.get("domain"),
                "path": str(source.relative_to(ROOT)).replace("\\", "/"),
                "sha256": source_hash,
                "source_page_count": len(reader.pages),
                "selected_page_start": start,
                "selected_page_end": end,
                "selected_pages": end - start + 1,
            }
        )
        for source_page in range(start, end + 1):
            writer.add_page(reader.pages[source_page - 1])
            page_map.append(
                {
                    "composite_page": len(page_map) + 1,
                    "source_label": part.get("label"),
                    "source_page": source_page,
                    "source_sha256": source_hash,
                }
            )
    expected_pages = int(spec.get("expected_pages") or 0)
    if len(page_map) != expected_pages:
        raise ValueError(f"Expected {expected_pages} pages, built {len(page_map)}")
    output_dir.mkdir(parents=True)
    source_pdf = output_dir / "source.pdf"
    with source_pdf.open("wb") as stream:
        writer.write(stream)
    manifest = {
        "schema_version": "falconest-composite-pdf-case-1.0",
        "case_id": spec.get("case_id"),
        "status": "DEVELOPMENT_COMPOSITE_NOT_HOLDOUT",
        "source_pdf": "source.pdf",
        "source_sha256": sha256_file(source_pdf),
        "page_count": len(page_map),
        "holdout": False,
        "gold_used": False,
        "score_eligible": False,
        "selection": spec.get("selection"),
        "sources": sources,
        "page_map": page_map,
        "claim_boundary": (
            "This concatenates existing development PDFs to test cross-domain 100-page "
            "runtime, routing and artifact completeness. It is not a new semantic holdout "
            "and cannot support an accuracy or generalization claim."
        ),
    }
    (output_dir / "composition.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build(args.spec, args.output)
    print(json.dumps({key: result[key] for key in ("case_id", "page_count", "source_sha256", "status")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
