# Falconest document-transcription benchmark

The benchmark is split into three evidence tiers.

1. `synthetic-unit`: deterministic PDFs with exact block, formula, table, image-fact,
   and reading-order annotations. These cases are safe for fast regression gates.
2. `real-stratified`: independently sourced born-digital, scanned, and hybrid
   documents. Every sampled page requires two annotators and adjudication.
3. `long-document`: complete 100-500 page documents used for failure rate,
   throughput, memory, page coverage, hierarchy, and cross-page table checks.

## Current deterministic cases

| Case | Text layer | Formula | Table | Images/chart | Multi-column | Gold |
|---|---|---:|---:|---:|---:|---:|
| `mixed-content-born-digital` | native | yes | yes | yes | yes | block-level |
| `mixed-content-scanned` | none | yes | yes | yes | yes | block-level |
| `mixed-content-degraded` | none | yes | yes | yes | yes | block-level |
| `smoke` | native | yes | yes | no | no | anchors only |
| `linear-algebra-strang-midchapter` | mixed/scan | dense | sparse | yes | no | anchors only |
| `linear-algebra-strang-full` | mixed/scan | dense | sparse | yes | mixed | none |

The three synthetic cases share semantic content intentionally: differences isolate
text-layer, OCR, and physical-degradation robustness. They do not replace the
required real-stratified corpus.

## Real-stratified acceptance matrix

Before any framework is promoted as the default, the corpus must contain at least:

- 30 independent documents and 100 adjudicated pages;
- Chinese, English, and mixed Chinese-English pages;
- native-text, image-only scan, unreliable-text-layer, and hybrid pages;
- single-column, multi-column, marginalia, footnotes, rotated blocks, and forms;
- inline/display math, matrices, aligned equations, cases, chemistry, and symbols;
- simple, merged-cell, formula-in-cell, and cross-page tables;
- photos, diagrams, flowcharts, plots, screenshots, seals, and text-in-image;
- low DPI, blur, skew, warp, shadow, low contrast, and JPEG artifacts.

For every real page, annotate block type, page, reading order, text, display-formula
LaTeX, ordered inline formulas, table cells/spans, image required facts, forbidden
facts, and source relationships. Use `benchmarks/gold.schema.json`.

## Promotion gates

A candidate must:

- have no protocol or deterministic validation failures;
- not regress gold CER/WER, display/inline formula exact match, or table cell accuracy;
- not regress image-fact recall or increase forbidden-fact hits;
- preserve every page and maintain globally consecutive reading order;
- disclose blocks that lack calibrated confidence or complete image narration;
- remain within the agreed p95 latency and peak-memory limits.

Pairwise Markdown similarity is diagnostic only and is never an accuracy gate.
Formula reports expose both literal LaTeX equality and canonical equality; the
latter removes presentation-only wrappers and equivalent matrix environments but
does not rewrite mathematical operators or values.
