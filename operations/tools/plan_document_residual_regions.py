from __future__ import annotations

import argparse
import json
from pathlib import Path

from pipeline.routing.region_execution import (
    build_document_residual_plan,
    render_region_crops,
)


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def read_json_value(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--document", required=True, type=Path)
    parser.add_argument("--risk-profile", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-jobs", type=int, default=64)
    parser.add_argument("--formulas", type=Path)
    parser.add_argument("--katex", type=Path)
    args = parser.parse_args()
    formula_validation = None
    if args.formulas or args.katex:
        if not args.formulas or not args.katex:
            parser.error("--formulas and --katex must be provided together")
        formula_validation = {
            "formulas": read_json_value(args.formulas.resolve()),
            "katex": read_json_value(args.katex.resolve()),
        }
    plan = build_document_residual_plan(
        read_json(args.document.resolve()),
        read_json(args.risk_profile.resolve()),
        max_jobs=args.max_jobs,
        formula_validation=formula_validation,
    )
    output = args.output.resolve()
    crops = render_region_crops(
        args.source.resolve(), plan, output / "crops", dpi=args.dpi
    )
    write_json(output / "residual-region-plan.json", plan)
    write_json(output / "residual-region-crops.json", crops)
    print(json.dumps({"plan": plan["summary"], "rendered": crops["rendered_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
