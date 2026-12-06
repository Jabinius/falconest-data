# Recovery status

This source snapshot was prepared on 2026-12-06 from the local Falconest document compute project. The original project remains the authoritative copy until upload and restoration are verified.

## Install a component from an empty clone on Windows

Run `powershell -ExecutionPolicy Bypass -File recovery/restore.ps1 -Component core` from the repository. PowerShell 7 is also supported. The script obtains uv 0.11.31 and CPython 3.12.13 independently of the original MinerU installation. Optional `-UvExe` and `-PythonExe` arguments support explicitly supplied tools of these versions. It refuses to overwrite any existing environment; `-Resume` is only for resuming an interrupted recovery environment.

Components: core, docling-2.114.0, docling-2.115.0, mineru-3.4.4, olmocr-evaluator, opendataloader. Locks capture installed package metadata, not proof of reproducibility. GPU package installation and representative inference must succeed before removing originals. Models, private configurations, input documents and evaluation datasets are intentionally not embedded in this snapshot.

## Important preservation rules

- MinerU `runtime/models` contains model weights, not disposable runtime libraries.
- Model revisions recorded as `master` are not immutable. Preserve the existing file hashes and a verified external copy before deleting those model files.
- Docling 2.114.0 and 2.115.0 are both referenced by the project.
- Experiments cited by reports, frozen holdout, human gold, source inputs and original predictions are evidence, not generic caches.
- Windows junctions are not stored in Git. `initialize-layout.ps1`, called by the restore script, recreates checked project-local compatibility aliases. Canonical source remains under `pipeline`, `operations` and `worker`. Relocated test project-root references were corrected in this snapshot.
- Existing `operations/tools/install-local.ps1` is legacy and depends on the original runtime. Use the recovery entry point while migration is in progress.
- Third-party source snapshots require preserving their licenses, revisions and local patches.
- The opendataloader component requires `-ArtifactsRoot` containing the exact original wheel described in `required-artifacts.json`. A JRE and representative PDF conversion must be validated separately.
- The front end was restored with Node 24.14.0 and pnpm 11.25.0. Its project-local `.npmrc` uses `https://registry.npmjs.org/` because the old user-configured Taobao registry certificate had expired. Use `pnpm install --frozen-lockfile` followed by `pnpm test` in `operations/web-admin`.
- This directory is not a full data backup. Refer to the private archive inventory for excluded paths.

## Models, CUDA and Java

The six Python components were independently rebuilt and passed dependency checks. See `STATUS.md` for the precise test scope and remaining failures. Downloads require working HTTPS access to GitHub, PyPI and the PyTorch CUDA wheel index. CUDA wheels are installed separately so that the PyTorch index cannot shadow generic package versions.

Docling conversion was verified offline using each version's preserved models. Supply their actual directory with `--artifacts-path`, and set `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` when testing without network model downloads. Git does not contain these models.

MinerU requires a local JSON configuration selected by `MINERU_TOOLS_CONFIG_JSON`. Set `models-dir.pipeline` to the preserved `runtime/models/modelscope/models/OpenDataLab--PDF-Extract-Kit-1.0/snapshots/master` and `models-dir.vlm` to `runtime/models/modelscope/models/OpenDataLab--MinerU2.5-Pro-2605-1.2B/snapshots/master`, relative to the MinerU version directory (use absolute paths in JSON). Use `MINERU_MODEL_SOURCE=local` and `MINERU_DEVICE_MODE=cuda`. Legacy configuration still contains obsolete pre-migration paths. Hybrid inference loaded DLLs from the existing CUDA installation; retain that installation unless its removal is separately validated. GPU drivers must also remain installed.

OpenDataLoader additionally needs Java on `PATH`. Validation used the preserved `OpenJDK21U-jre_x64_windows_hotspot_21.0.11_10.zip`, SHA-256 `be26677aaa20b39a62edcaab4c8857a8b76673b0f45abc0b6143b142b62717e4`. Extract it to a chosen tools directory and prepend its `bin` directory to the process PATH. This Java step is manual and is not performed by `restore.ps1`.

The original scheduled worker task also contains an obsolete configuration path. Its environment is retained; review the task and migrate its argument to the actual `worker/config/worker.local.yaml` before enabling a restored worker. Local worker configuration and credentials are excluded from Git.

## Validation gates

1. Upload to the repository authorized by the owner and compare commit/file hashes after cloning. The owner authorized public publication to `Jabinius/falconest-data` on 2026-12-06.
2. Restore each selected environment without using the original project's Python or site-packages.
3. Run dependency checks, project tests, front-end build, and inference on representative samples.
4. Verify independent copies of all non-reconstructible data.
5. Delete only the exact environment or asset group that has passed its gate; do not recursively remove a framework's whole runtime directory.
