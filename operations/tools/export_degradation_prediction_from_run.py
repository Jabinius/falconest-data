from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MATRIX = ROOT / "benchmarks/challenges/pdf-richtext-degradation-v1/manifest.json"


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8", errors="strict"))
    if not isinstance(value, dict):
        raise TypeError(path)
    return value


def _block_markdown(block: dict[str, Any]) -> str:
    table = block.get("table") if isinstance(block.get("table"), dict) else {}
    for value in (
        block.get("markdown"),
        block.get("text"),
        table.get("markdown"),
        (block.get("natural_language") or {}).get("text")
        if isinstance(block.get("natural_language"), dict)
        else None,
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _block_html(block: dict[str, Any]) -> str:
    for value in (
        block.get("html"),
        (block.get("table") or {}).get("html")
        if isinstance(block.get("table"), dict)
        else None,
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def export(
    run_dir: Path,
    matrix_path: Path,
    *,
    timing_authoritative: bool = True,
    measurement_note: str = "",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    run = _read(run_dir / "run.json")
    document = _read(run_dir / "document.json")
    matrix = _read(matrix_path.resolve())
    expected_sha = str(matrix["output_pdf_sha256"])
    if run.get("source_sha256") != expected_sha:
        raise ValueError("run source SHA does not match degradation matrix")
    source_path = Path(str(run["source"])).resolve()
    expected_source = (ROOT / str(matrix["output_pdf"])).resolve()
    if source_path != expected_source:
        raise ValueError("run source path does not match degradation matrix")

    blocks_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for block in document.get("blocks") or []:
        if isinstance(block, dict) and isinstance(block.get("page"), int):
            blocks_by_page[int(block["page"])].append(block)
    pages: list[dict[str, Any]] = []
    expected_pages = int(matrix["summary"]["derived_pages"])
    for number in range(1, expected_pages + 1):
        blocks = sorted(
            blocks_by_page.get(number, []),
            key=lambda item: (int(item.get("reading_order") or 0), str(item.get("id") or "")),
        )
        markdown = "\n\n".join(filter(None, (_block_markdown(block) for block in blocks)))
        html = "\n".join(filter(None, (_block_html(block) for block in blocks)))
        pages.append(
            {
                "page_number": number,
                "status": "NEEDS_REVIEW" if not markdown.strip() and not html.strip() else run.get("status", "NEEDS_REVIEW"),
                "markdown": markdown,
                "html": html,
                "block_count": len(blocks),
            }
        )
    result = {
        "schema_version": "falconest-pdf-degradation-prediction-1.0",
        "framework": run.get("framework"),
        "version": run.get("version"),
        "mode": run.get("mode"),
        "run_id": run.get("run_id"),
        "run_status": run.get("status"),
        "source_pdf": str(source_path),
        "source_pdf_sha256": run.get("source_sha256"),
        "elapsed_seconds": run.get("elapsed_seconds"),
        "timing_authoritative": timing_authoritative,
        "measurement_note": measurement_note,
        "raw_root": str((run_dir / "raw").resolve()),
        "pages": pages,
        "claim_boundary": (
            "Page predictions exported from the immutable unified run. Empty pages remain explicit "
            "NEEDS_REVIEW predictions and are not dropped or filled from Gold."
        ),
    }
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if "\ufffd" in payload:
        raise ValueError("prediction contains U+FFFD")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument(
        "--timing-authoritative",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--measurement-note", default="")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite {args.output}")
    result = export(
        args.run_dir,
        args.matrix,
        timing_authoritative=args.timing_authoritative,
        measurement_note=args.measurement_note,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"pages": len(result["pages"]), "run_status": result["run_status"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
