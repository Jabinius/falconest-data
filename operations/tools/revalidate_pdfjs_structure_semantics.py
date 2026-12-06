from __future__ import annotations

import json

from pipeline.renormalize import renormalize
from pipeline.util import PROJECT_ROOT


ROOT = PROJECT_ROOT / "benchmarks" / "runs" / "pdfjs-structure-matrix-v1-20260804"


def main() -> int:
    rows = []
    for run_dir in sorted(
        ROOT.glob("*-resilient-local-pdf-semantic-first-safe-fallback")
    ):
        rows.append(renormalize(run_dir))
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
