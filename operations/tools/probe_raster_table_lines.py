"""Gold-free raster table-line probe for the public-gap candidate pages."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _runtime_imports(project_root: Path) -> tuple[Any, Any]:
    runtime = project_root / "frameworks" / "docling" / "versions" / "2.115.0" / ".venv" / "Lib" / "site-packages"
    if str(runtime) not in sys.path:
        sys.path.insert(0, str(runtime))
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    return cv2, np


def probe(run_root: Path, pdf_root: Path, project_root: Path) -> list[dict[str, Any]]:
    cv2, np = _runtime_imports(project_root)
    rows: list[dict[str, Any]] = []
    for index, pdf in enumerate(sorted(pdf_root.glob("*.pdf")), 1):
        raw = run_root / f"gap-{index:02d}" / "raw"
        manifest = json.loads((raw / "facsimile-manifest.json").read_text(encoding="utf-8"))
        image_path = raw / str(manifest["pages"][0]["source_asset"])
        image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise RuntimeError(f"Unable to read raster page: {image_path}")
        binary = cv2.threshold(image, 200, 255, cv2.THRESH_BINARY_INV)[1]
        horizontal_kernel = max(12, image.shape[1] // 35)
        vertical_kernel = max(12, image.shape[0] // 35)
        horizontal = cv2.morphologyEx(
            binary,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (horizontal_kernel, 1)),
        )
        vertical = cv2.morphologyEx(
            binary,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (1, vertical_kernel)),
        )
        payload = json.loads(
            (raw / "_falconest_native_ocr_hybrid_pages.json").read_text(encoding="utf-8")
        )
        page = payload["hybrid_pdf_pages"][0]
        rows.append(
            {
                "index": index,
                "name": pdf.stem,
                "shape": [int(image.shape[0]), int(image.shape[1])],
                "horizontal_components": len(
                    cv2.findContours(horizontal, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
                ),
                "vertical_components": len(
                    cv2.findContours(vertical, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
                ),
                "horizontal_pixels": int(np.count_nonzero(horizontal)),
                "vertical_pixels": int(np.count_nonzero(vertical)),
                "ocr_detections": len(page.get("ocr_detections") or []),
                "blocks": len(page.get("parsing_res_list") or []),
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--pdf-root", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = probe(args.run_root.resolve(), args.pdf_root.resolve(), args.project_root.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(rows, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
