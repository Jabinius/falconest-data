from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from pypdf import PdfReader, PdfWriter


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_pages(source: Path, output: Path, pages: list[int]) -> dict[str, object]:
    if not pages or any(page < 1 for page in pages) or len(set(pages)) != len(pages):
        raise ValueError("Pages must be unique positive 1-based integers.")
    reader = PdfReader(str(source))
    if max(pages) > len(reader.pages):
        raise ValueError(
            f"Requested page {max(pages)}, but source has {len(reader.pages)} pages."
        )
    writer = PdfWriter()
    for page in pages:
        writer.add_page(reader.pages[page - 1])
    writer.add_metadata(
        {
            "/FalconestSourceSha256": _sha256(source),
            "/FalconestSourcePages": ",".join(str(page) for page in pages),
        }
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("wb") as stream:
        writer.write(stream)
    temporary.replace(output)
    reopened = PdfReader(str(output))
    if len(reopened.pages) != len(pages):
        raise RuntimeError("Output page-count verification failed.")
    return {
        "source": str(source.resolve()),
        "source_sha256": _sha256(source),
        "output": str(output.resolve()),
        "output_sha256": _sha256(output),
        "source_pages": pages,
        "page_count": len(pages),
        "size_bytes": output.stat().st_size,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pages", type=int, nargs="+", required=True)
    args = parser.parse_args()
    report = extract_pages(
        args.source.resolve(), args.output.resolve(), args.pages
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
