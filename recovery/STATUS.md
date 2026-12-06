# Recovery validation — 2026-12-06

## Completed

- Source was copied from the original working directory without following junctions, then compared file-by-file using SHA-256. The original source remains untouched.
- Captured six environments from installed distribution metadata: core (58 packages), Docling 2.114.0 (108), Docling 2.115.0 (104), MinerU 3.4.4 (148), olmOCR evaluator (13), opendataloader (2).
- Independently downloaded CPython 3.12.13 and rebuilt core from its version list, without using the original Python or site-packages. The project was installed editable; `uv pip check` passed for 59 installed packages.
- Front-end dependencies were restored with the existing pnpm lockfile and the official npm registry. The production build succeeded after preserving the actual source file `build/sites-vite-plugin.ts` and the non-secret `.openai/hosting.json` configuration.
- Initial credential scanning found no high-confidence tokens/private keys. Fifteen broad-pattern candidates were mappings, LaTeX tokens or documented placeholders. This is a scoped scan, not a guarantee that all private content is absent.
- Third-party repository identities and revisions are recorded in `third-party-sources.json`. Original nested Git metadata remains in the source project; staged deletions in MMLongBench-Doc have not been discarded.

## Not yet passed

- A selected 45-test Python suite returned 44 passes and one failure: Docling conversion readiness requires its separate runtime and models, which were not copied into the source snapshot.
- Admin API tests require external human-Gold manifests. These are data dependencies, not disposable test caches.
- The front-end rendered-HTML suite returned 2 passes and 1 failure: the main page response did not contain the expected server-rendered Chinese navigation label. No assertion was weakened to hide the failure.
- Legacy test roots assumed tests were in the project root. The snapshot corrects project-root calculations for relocated tests and recreates explicit Windows compatibility aliases.
- GPU environments, all-framework inference, JRE recovery, and a complete data-assisted regression suite have not been validated.
- The owner explicitly authorized public publication to `Jabinius/falconest-data`. Remote push and clone checks are recorded in the local execution report.
- Independent model/data backup is not configured. Local inventories are not an independent backup.

## Cleanup gate

Do not delete the original environments, models, source data or cited experiment results based only on this source snapshot. Confirm the relevant restoration and remote/backup checks first.

The experimental results include evidence supporting a 584-page three-workflow comparison, knowledge-graph suitability review, holdout evaluation and human-Gold workflows. Preserve their reports and necessary original predictions. Identical experiment files were identified for review, but paths may be referenced and shared bytes alone do not establish that deletion is safe.
