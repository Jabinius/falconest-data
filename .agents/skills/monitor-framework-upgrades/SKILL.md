---
name: monitor-framework-upgrades
description: Monitor MinerU, Docling, and PaddleOCR releases; compare upstream versions with the project registry; prepare isolated candidate environments; run the same offline document benchmark against old and new versions; and generate compatibility and capability-difference reports. Use when checking framework updates, evaluating a document-recognition upgrade, or deciding whether to promote a candidate version.
---

# Monitor framework upgrades

Work from the project root containing `frameworks/registry.json`.

1. Run `scripts/check_versions.py --project-root <root> --output <report.json>`.
   - Ignore prereleases unless the user explicitly requests them.
   - Use only official GitHub Releases or PyPI metadata.
2. Read `references/upgrade-policy.md` before preparing a candidate.
3. Run `scripts/prepare_candidate.py` without `--execute` to review the installation plan.
4. Run it again with `--execute` only when installation/download is authorized.
   - Keep the current version and models intact.
   - Add the candidate to the registry without changing `current`.
5. Run `scripts/run_upgrade_benchmark.py` with the same input, modes, and output root for baseline and candidate.
6. Run `scripts/generate_upgrade_report.py` on the comparison report.
7. Recommend promotion only when the report has no blocking compatibility failure.

Never change `frameworks.<name>.current` automatically. Never delete the baseline environment. Keep prerelease evaluation opt-in and label it clearly.

