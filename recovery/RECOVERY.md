# Recovery status

This source snapshot was prepared on 2026-12-06 from the local Falconest document compute project. The original project remains the authoritative copy until upload and restoration are verified.

## Install a component from an empty clone on Windows

Run `powershell -ExecutionPolicy Bypass -File recovery/restore.ps1 -Component core` from the repository. PowerShell 7 is also supported. The script obtains uv 0.11.31 and CPython 3.12.13 independently of the original MinerU installation. Optional `-UvExe` and `-PythonExe` arguments support explicitly supplied tools of these versions. It refuses to overwrite any existing environment.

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

## Validation gates

1. Upload to the repository authorized by the owner and compare commit/file hashes after cloning. The owner authorized public publication to `Jabinius/falconest-data` on 2026-12-06.
2. Restore each selected environment without using the original project's Python or site-packages.
3. Run dependency checks, project tests, front-end build, and inference on representative samples.
4. Verify independent copies of all non-reconstructible data.
5. Delete only the exact environment or asset group that has passed its gate; do not recursively remove a framework's whole runtime directory.
