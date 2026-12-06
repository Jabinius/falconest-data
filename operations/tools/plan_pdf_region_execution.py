from __future__ import annotations

import argparse
import json
from pathlib import Path

from pipeline.routing.pdf_region_risk import analyze_pdf
from pipeline.routing.region_execution import (
    build_region_execution_plan,
    render_region_crops,
)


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
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--max-region-jobs-per-page", type=int, default=12)
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    source = args.source.resolve()
    output = args.output.resolve()
    profile = analyze_pdf(source)
    plan = build_region_execution_plan(
        profile,
        max_region_jobs_per_page=args.max_region_jobs_per_page,
    )
    write_json(output / "region-risk-profile.json", profile)
    write_json(output / "region-execution-plan.json", plan)
    crops = None
    if args.render:
        crops = render_region_crops(source, plan, output / "crops", dpi=args.dpi)
        write_json(output / "region-crops.json", crops)
    print(
        json.dumps(
            {
                "plan": plan["summary"],
                "rendered_count": crops["rendered_count"] if crops else 0,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
