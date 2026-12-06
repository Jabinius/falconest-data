from __future__ import annotations

import argparse
import json
from pathlib import Path

from pipeline.fusion.residual_fields import evaluate_source_grounded_image_text


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(path)
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--document", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--paddle-report", required=True, type=Path)
    parser.add_argument("--florence-report", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--threshold", type=float, default=0.9)
    args = parser.parse_args()
    report = evaluate_source_grounded_image_text(
        read_json(args.document.resolve()),
        args.source.resolve(),
        read_json(args.paddle_report.resolve()),
        read_json(args.florence_report.resolve()) if args.florence_report else None,
        similarity_threshold=args.threshold,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
