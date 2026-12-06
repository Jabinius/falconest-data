from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from pypdf import PdfReader, PdfWriter


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_input(value: str) -> tuple[str, Path]:
    item_id, separator, path = value.partition("=")
    if not separator or not item_id or not path:
        raise argparse.ArgumentTypeError("Expected ID=PDF_PATH")
    return item_id, Path(path).resolve()


def compose(
    inputs: list[tuple[str, Path]],
    output: Path,
    manifest_path: Path,
    *,
    status: str = "DEVELOPMENT_DIAGNOSTIC_NOT_HOLDOUT",
    selection_policy: str = (
        "Selected post-hoc from the worst official OmniDocBench dev-70 "
        "text, reading-order, table, and formula pages."
    ),
    claim_boundary: str = (
        "This diagnostic PDF is development data selected using Gold "
        "metrics. It may guide experiments but cannot estimate holdout "
        "accuracy or support promotion."
    ),
) -> dict[str, object]:
    if not inputs:
        raise ValueError("At least one input PDF is required.")
    ids = [item_id for item_id, _ in inputs]
    if len(ids) != len(set(ids)):
        raise ValueError("Input IDs must be unique.")
    if output.exists() or manifest_path.exists():
        raise FileExistsError("Output PDF or manifest already exists.")
    writer = PdfWriter()
    pages: list[dict[str, object]] = []
    output_page = 0
    for item_id, source in inputs:
        if not source.is_file():
            raise FileNotFoundError(source)
        reader = PdfReader(str(source))
        if len(reader.pages) != 1:
            raise ValueError(f"Diagnostic input must contain one page: {source}")
        writer.add_page(reader.pages[0])
        output_page += 1
        pages.append(
            {
                "output_page": output_page,
                "id": item_id,
                "source": str(source),
                "source_sha256": sha256(source),
            }
        )
    writer.add_metadata(
        {
            "/FalconestDiagnostic": "development-only",
            "/FalconestItemIds": ",".join(ids),
        }
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("wb") as stream:
        writer.write(stream)
    temporary.replace(output)
    if len(PdfReader(str(output)).pages) != len(inputs):
        raise RuntimeError("Output page-count verification failed.")
    manifest = {
        "schema_version": "1.0",
        "status": status,
        "output": str(output),
        "output_sha256": sha256(output),
        "page_count": len(pages),
        "pages": pages,
        "selection_policy": selection_policy,
        "score_eligible": False,
        "holdout": False,
        "claim_boundary": claim_boundary,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        action="append",
        type=parse_input,
        required=True,
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument(
        "--status", default="DEVELOPMENT_DIAGNOSTIC_NOT_HOLDOUT"
    )
    parser.add_argument(
        "--selection-policy",
        default=(
            "Selected post-hoc from the worst official OmniDocBench dev-70 "
            "text, reading-order, table, and formula pages."
        ),
    )
    parser.add_argument(
        "--claim-boundary",
        default=(
            "This diagnostic PDF is development data selected using Gold metrics. "
            "It may guide experiments but cannot estimate holdout accuracy or "
            "support promotion."
        ),
    )
    args = parser.parse_args()
    report = compose(
        args.input,
        args.output.resolve(),
        args.manifest.resolve(),
        status=args.status,
        selection_policy=args.selection_policy,
        claim_boundary=args.claim_boundary,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
