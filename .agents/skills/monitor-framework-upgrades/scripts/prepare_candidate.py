from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def _installed_torch_versions(python: Path) -> dict[str, str | None]:
    completed = subprocess.run(
        [
            str(python),
            "-c",
            (
                "import json, torch, torchvision; "
                "print(json.dumps({'torch': torch.__version__, "
                "'torchvision': torchvision.__version__, "
                "'cuda': torch.version.cuda}))"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument(
        "--framework", choices=("mineru", "docling", "paddleocr-vl"), required=True
    )
    parser.add_argument("--version", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    root = args.project_root.resolve()
    candidate = root / "frameworks" / args.framework / "versions" / args.version
    registry_path = root / "frameworks" / "registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    current = registry["frameworks"][args.framework]["current"]
    baseline_entry = registry["frameworks"][args.framework]["versions"][current]
    baseline_manifest = json.loads(
        (root / baseline_entry["manifest"]).read_text(encoding="utf-8")
    )
    miner_runtime = root / "frameworks" / "mineru" / "versions" / "3.4.4" / "runtime"
    uv = miner_runtime / "tools" / "uv.exe"
    python = (
        miner_runtime
        / "runtime"
        / "python"
        / "cpython-3.12-windows-x86_64-none"
        / "python.exe"
    )
    if args.framework == "paddleocr-vl":
        major_minor = ".".join(args.version.split(".")[:2])
        image = (
            "ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/"
            f"paddleocr-vl:paddleocr{major_minor}-nvidia-gpu-offline"
        )
        commands = [["docker", "pull", image]]
        runtime = {
            "kind": "docker",
            "image": image,
            "image_digest": None,
            "network": "none",
        }
    else:
        package = "docling" if args.framework == "docling" else "mineru"
        commands = [
            [str(uv), "venv", str(candidate / ".venv"), "--python", str(python)],
            [
                str(uv),
                "pip",
                "install",
                "--python",
                str(candidate / ".venv" / "Scripts" / "python.exe"),
                f"{package}=={args.version}",
            ],
        ]
        if args.framework == "docling":
            baseline_python = (
                root / baseline_manifest["runtime"]["path"] / "Scripts" / "python.exe"
            )
            torch_versions = _installed_torch_versions(baseline_python)
            cuda = torch_versions["cuda"]
            if cuda:
                torch_index = (
                    "https://download.pytorch.org/whl/cu"
                    + cuda.replace(".", "")
                )
                commands.append(
                    [
                        str(uv),
                        "pip",
                        "install",
                        "--python",
                        str(candidate / ".venv" / "Scripts" / "python.exe"),
                        f"torch=={torch_versions['torch']}",
                        f"torchvision=={torch_versions['torchvision']}",
                        "--index-url",
                        torch_index,
                    ]
                )
        runtime = {
            "kind": "windows-venv",
            "path": str((candidate / ".venv").relative_to(root)).replace("\\", "/"),
            "python": baseline_manifest["runtime"].get("python"),
            "cuda": baseline_manifest["runtime"].get("cuda"),
            "torch": baseline_manifest["runtime"].get("torch"),
            "observed_driver": baseline_manifest["runtime"].get("observed_driver"),
        }
    print(
        json.dumps(
            {
                "framework": args.framework,
                "baseline": current,
                "candidate": args.version,
                "candidate_path": str(candidate),
                "commands": commands,
                "will_change_current": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not args.execute:
        return 0
    candidate.mkdir(parents=True, exist_ok=True)
    for command in commands:
        subprocess.run(command, cwd=root, check=True)
    models = []
    if args.framework == "docling":
        models = [
            {
                "name": "docling-core-models",
                "revision": "pending-download-and-integrity-lock",
                "path": f"models/docling/{args.version}",
            }
        ]
    manifest = {
        **baseline_manifest,
        "version": args.version,
        "status": "candidate",
        "runtime": runtime,
        "models": models,
        "model_integrity": {
            "path": (
                f"frameworks/{args.framework}/versions/"
                f"{args.version}/model-integrity.json"
            ),
            "sha256": None,
        },
    }
    manifest_path = candidate / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    registry["frameworks"][args.framework]["versions"][args.version] = {
        "manifest": str(manifest_path.relative_to(root)).replace("\\", "/"),
        "adapter": baseline_entry["adapter"],
    }
    registry_path.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
