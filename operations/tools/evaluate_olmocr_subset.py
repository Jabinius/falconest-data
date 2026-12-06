from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.validation.olmocr_bench import evaluate_subset


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate Markdown outputs with the pinned official olmOCR-bench "
            "fact-test implementation. Missing outputs fail closed."
        )
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("outputs_root", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--split", choices=("dev", "holdout", "all"), default="dev")
    parser.add_argument(
        "--unlock-frozen-holdout",
        action="store_true",
        help="Required for holdout/all; use only after the policy is frozen.",
    )
    parser.add_argument("--verified-only", action="store_true")
    parser.add_argument("--browser-executable", type=Path)
    parser.add_argument("--framework")
    parser.add_argument("--version")
    parser.add_argument("--mode")
    args = parser.parse_args()

    report = evaluate_subset(
        args.manifest.resolve(),
        args.outputs_root.resolve(),
        split=args.split,
        allow_holdout=args.unlock_frozen_holdout,
        verified_only=args.verified_only,
        browser_executable=(
            args.browser_executable.resolve()
            if args.browser_executable
            else None
        ),
        conversion_profile={
            "framework": args.framework,
            "version": args.version,
            "mode": args.mode,
        },
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
