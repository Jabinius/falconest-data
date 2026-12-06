from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pipeline.util import PROJECT_ROOT
from worker.config import load_config
from worker.service import ComputeWorker


def main() -> int:
    parser = argparse.ArgumentParser(prog="falconest-worker")
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "worker" / "config" / "worker.yaml",
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--stdout-log",
        type=Path,
        help="Append process stdout to this file (used by the Windows launcher).",
    )
    parser.add_argument(
        "--stderr-log",
        type=Path,
        help="Append process stderr to this file (used by the Windows launcher).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate config, MySQL protocol 2.0, local profiles, and registration compatibility without claiming a job.",
    )
    args = parser.parse_args()
    if args.stdout_log:
        args.stdout_log.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = args.stdout_log.open("a", encoding="utf-8", buffering=1)
    if args.stderr_log:
        args.stderr_log.parent.mkdir(parents=True, exist_ok=True)
        sys.stderr = args.stderr_log.open("a", encoding="utf-8", buffering=1)
    try:
        config = load_config(args.config.resolve())
        worker = ComputeWorker(config)
        if args.check:
            result = worker.check()
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return 0 if result["ok"] else 2
        worker.run_forever(once=args.once)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
