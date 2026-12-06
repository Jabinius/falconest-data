from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--framework", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--gold", type=Path)
    args = parser.parse_args()
    root = args.project_root.resolve()
    runs = []
    for label, version in (("baseline", args.baseline), ("candidate", args.candidate)):
        run_id = f"upgrade-{args.framework}-{version}-{label}"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pipeline.cli",
                "convert",
                "--framework",
                args.framework,
                "--version",
                version,
                "--mode",
                args.mode,
                "--input",
                str(args.input.resolve()),
                "--output-root",
                str(args.output_root.resolve()),
                "--run-id",
                run_id,
            ],
            cwd=root,
            check=True,
        )
        runs.append(args.output_root.resolve() / run_id)
    report_dir = args.output_root.resolve() / "comparison"
    comparison_command = [
        sys.executable,
        "-m",
        "pipeline.validation.compare",
        *(str(item) for item in runs),
        "--report-dir",
        str(report_dir),
    ]
    if args.gold:
        comparison_command.extend(["--gold", str(args.gold.resolve())])
    subprocess.run(
        comparison_command,
        cwd=root,
        check=True,
    )
    print(report_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
