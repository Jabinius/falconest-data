# Upgrade policy

## Sources

- MinerU: `https://api.github.com/repos/opendatalab/MinerU/releases`
- Docling: `https://pypi.org/pypi/docling/json`
- PaddleOCR: `https://api.github.com/repos/PaddlePaddle/PaddleOCR/releases`

## Isolation

- Install every candidate under `frameworks/<framework>/versions/<version>/`.
- Pin package versions and record model revisions or container digest.
- Reuse a model only when its revision and file hashes match.
- Disable remote model services during benchmarks.
- Register a candidate with `status: candidate`; do not change the current pointer.

## Blocking regressions

- Missing pages or required artifacts.
- `document.json` cannot be normalized.
- Production inference requires network access.
- Formula rendering or structural validation becomes worse on the golden sample.
- Existing website/worker result contract changes without an explicit migration.

## Warnings

- Runtime or peak memory exceeds 150% of the baseline.
- Formula, word, table, or anchor metrics decline without a compensating capability gain.
- Upstream version is a prerelease.

Only human-verified gold text supports CER/WER. Cross-framework agreement is not ground truth.

