# Recovery validation — 2026-12-06

## Completed

- Source was copied from the original working directory without following junctions, then compared file-by-file using SHA-256. The original source remains untouched.
- Captured six environments from installed distribution metadata: core (58 packages), Docling 2.114.0 (108), Docling 2.115.0 (104), MinerU 3.4.4 (148), olmOCR evaluator (13), opendataloader (2).
- Independently downloaded CPython 3.12.13 and rebuilt all six environments without using the original Python or site-packages. `uv pip check` passed for each environment; core includes the editable project (59 distributions).
- The selected Python suite passed all 45 tests after restoring Docling and connecting the preserved local models.
- Both Docling versions converted a generated one-page PDF using CUDA and offline local models. CUDA tensor execution also passed.
- MinerU pipeline and hybrid-engine modes both converted the same PDF correctly with local models. Hybrid used the existing system CUDA DLL directory, so this does not establish that the CUDA Toolkit can be removed.
- OpenDataLoader converted the PDF to JSON and Markdown with the exact preserved wheel and an independently extracted, hash-checked Temurin JRE 21.0.11+10.
- The olmOCR evaluator passed a text-presence smoke test. Browser/formula evaluation is outside this validation.
- Published source was independently cloned from GitHub and all 2397 tracked file entries matched; `git fsck --full` passed. Public publication was explicitly authorized by the owner.
- Front-end dependencies were restored with the existing pnpm lockfile and the official npm registry. The production build succeeded after preserving the actual source file `build/sites-vite-plugin.ts` and the non-secret `.openai/hosting.json` configuration.
- Initial credential scanning found no high-confidence tokens/private keys. Fifteen broad-pattern candidates were mappings, LaTeX tokens or documented placeholders. This is a scoped scan, not a guarantee that all private content is absent.
- Third-party repository identities and revisions are recorded in `third-party-sources.json`. Original nested Git metadata remains in the source project; staged deletions in MMLongBench-Doc have not been discarded.

## Not yet passed

- Admin API tests require external human-Gold manifests. These are data dependencies, not disposable test caches.
- The front-end rendered-HTML suite returned 2 passes and 1 failure: the main page response did not contain the expected server-rendered Chinese navigation label. No assertion was weakened to hide the failure.
- Legacy test roots assumed tests were in the project root. The snapshot corrects project-root calculations for relocated tests and recreates explicit Windows compatibility aliases.
- A complete data-assisted regression suite, complex-document accuracy, and browser/formula evaluation have not been validated. A one-page smoke test is not a quality benchmark.
- Original MinerU configuration referenced pre-migration model paths; the smoke test used a separate configuration with verified current paths. Local configuration must be migrated when restoring.
- Independent model/data backup is not configured. Local inventories are not an independent backup.

## Cleanup gate

On 2026-12-07, approved execution removed the four validated original environments (both Docling versions, MinerU and OpenDataLoader), all six temporary validation environments, and two temporary package caches. All 12 exact targets were confirmed absent. D: free space increased by 28,686,577,664 bytes (26.72 GiB), including space used by this validation. The 87,432 inventoried model/experiment files remain present with unchanged sizes; full SHA-256 hashes were not recomputed in this post-cleanup check. The original core worker environment, frontend dependencies, evaluator, models, experiments, CUDA installation and drivers remain in place.

The original Docling and MinerU Python environments and the OpenDataLoader Python environment passed restoration and representative conversion gates. Cleanup is limited to exact environment paths; retain model directories and the CUDA installation. The original core worker environment, frontend dependencies, and evaluator are retained pending worker configuration and the remaining regression checks. Local execution records state which deletions actually succeeded.

Temporary environments and package caches created for this recovery validation are disposable after logs are saved. Original models, source data and cited experiment results are not authorized for deletion without their separate preservation gates.

The experimental results include evidence supporting a 584-page three-workflow comparison, knowledge-graph suitability review, holdout evaluation and human-Gold workflows. Preserve their reports and necessary original predictions. Identical experiment files were identified for review, but paths may be referenced and shared bytes alone do not establish that deletion is safe.
