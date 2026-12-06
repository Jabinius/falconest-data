from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from pypdf import PdfReader, PdfWriter


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_page_range(
    source: Path, output: Path, first_page: int, last_page: int
) -> dict[str, object]:
    if first_page < 1 or last_page < first_page:
        raise ValueError("Pages must be a non-empty inclusive 1-based range.")

    reader = PdfReader(str(source))
    if last_page > len(reader.pages):
        raise ValueError(
            f"Requested page {last_page}, but source has {len(reader.pages)} pages."
        )

    writer = PdfWriter()
    for page_index in range(first_page - 1, last_page):
        writer.add_page(reader.pages[page_index])
    writer.add_metadata(
        {
            "/FalconestSourceSha256": sha256_file(source),
            "/FalconestSourcePages": f"{first_page}-{last_page}",
        }
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("wb") as stream:
        writer.write(stream)
    temporary.replace(output)

    reopened = PdfReader(str(output))
    expected_pages = last_page - first_page + 1
    if len(reopened.pages) != expected_pages:
        raise RuntimeError(
            f"Output verification failed: expected {expected_pages} pages, "
            f"got {len(reopened.pages)}."
        )
    return {
        "source": str(source.resolve()),
        "source_sha256": sha256_file(source),
        "output": str(output.resolve()),
        "output_sha256": sha256_file(output),
        "first_page": first_page,
        "last_page": last_page,
        "page_count": expected_pages,
        "size_bytes": output.stat().st_size,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--first-page", type=int, required=True)
    parser.add_argument("--last-page", type=int, required=True)
    args = parser.parse_args()
    report = extract_page_range(
        args.source.resolve(),
        args.output.resolve(),
        args.first_page,
        args.last_page,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
