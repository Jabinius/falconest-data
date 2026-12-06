# PDF mixed-content transcription capability assessment

Assessment date: 2026-07-28  
Frameworks: MinerU 3.4.4, Docling 2.114.0  
Corpus: deterministic born-digital, image-only scan, and degraded scan; three
pages per case with Chinese/English text, inline and display math, tables,
diagram, chart, two-column reading order, list, and footnote.

## Measured results

CER and WER compare the complete normalized fact stream with Gold. Formula
accuracy is canonical equality: it removes presentation-only LaTeX differences.
Literal equality remains available separately and was zero for every tested
profile. Image accuracy is required-fact recall after content-based image
alignment.

| Case | Profile | CER | WER | Display formula | Inline formula | Table cells | Image facts | Seconds |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| born-digital | MinerU hybrid-high | 0.281 | 0.309 | 1.000 | 0.667 | 1.000 | 1.000 | 45.7 |
| born-digital | MinerU vlm-engine | 0.234 | 0.258 | 1.000 | 0.333 | 1.000 | 1.000 | 38.5 |
| born-digital | Docling standard-accurate | 0.146 | 0.201 | 0.000 | 0.000 | 1.000 | 0.889 | 17.0 |
| image-only scan | MinerU hybrid-high | 0.234 | 0.258 | 1.000 | 0.333 | 1.000 | 1.000 | 39.7 |
| image-only scan | MinerU vlm-engine | 0.234 | 0.258 | 1.000 | 0.333 | 1.000 | 1.000 | 36.6 |
| image-only scan | Docling standard-accurate | 0.193 | 0.325 | 0.500 | 0.000 | 0.944 | 0.667 | 19.2 |
| degraded scan | MinerU hybrid-high | 0.238 | 0.263 | 0.500 | 0.333 | 1.000 | 1.000 | 37.8 |
| degraded scan | MinerU vlm-engine | 0.238 | 0.263 | 0.500 | 0.333 | 1.000 | 1.000 | 34.9 |
| degraded scan | Docling standard-accurate | 0.323 | 0.675 | 0.000 | 0.000 | 0.944 | 0.667 | 17.3 |

The 1.000 MinerU display-formula score on born-digital and scanned cases includes
one deterministic repair of an orphan right-hand-side exponent
(`= ^{1/3}` to `= \frac{1}{3}`). The recognizer value is retained as
`latex_source`, the rule is recorded in `formula_repairs`, and the block requires
review. The degraded case did not match this safe repair rule and therefore
remains at 0.500.

## Operational decision

- A single-tool default should remain MinerU `hybrid-high` when inline math
  recall matters. Use MinerU `vlm-engine` when throughput is more important; on
  this corpus it was faster and otherwise nearly identical, but missed more
  inline formulas on the born-digital page.
- Docling is the strongest fast text candidate for clean born-digital input. It
  should not be the sole recognizer for formula- or image-heavy documents.
- For scanned and degraded input, MinerU should be primary. Docling can be used
  as an independent text candidate, not as the authoritative formula/image
  source.
- The target architecture is block-level fusion: Docling text candidates plus
  MinerU layout, formulas, tables, and visual facts, followed by explicit
  disagreement and review gates. Selecting one whole-document output cannot
  reach the stated goal.
- Natural-language narration is a derived accessibility/LLM layer. It never
  replaces extracted `text`, `latex`, table cells, image facts, bounding boxes,
  or provenance.

## What is fixed

- MinerU v2 rich spans, inline formulas, captions, chart descriptions, tables,
  assets, subtypes, and footnotes are preserved.
- Docling captions are separated from embedded image OCR; enrichment is enabled
  only when local artifacts exist.
- PaddleOCR-VL multi-page JSON/Markdown is merged and normalized with layout
  confidence, although the framework could not be benchmarked in this run
  because the Docker Desktop daemon was unavailable.
- Gold evaluation now covers CER/WER, reading-order block types, literal and
  canonical formulas, inline formulas, table cells, and required/forbidden image
  facts. Extra picture blocks no longer shift all image matches.
- Deterministic formula repairs preserve the raw value and remain reviewable.
- `document.txt` uses grounded narration; `document.json` and `document.md`
  retain the loss-minimizing fact layer.
- Evidence rendering selects representative formula/table/image pages instead
  of showing only page one.
- The matrix runner can compare repeated `framework=mode` profiles in one run.

## Remaining gaps

No tested profile is perfect. The main residuals are:

- inline-formula exact recall is only 0.333-0.667 for MinerU and zero for
  Docling;
- degraded display-formula accuracy is 0.500;
- full-stream CER remains 0.146-0.323 because layout labels, list formatting,
  captions, footnotes, and formula serialization still differ from Gold;
- recognizer confidence is absent for most MinerU and Docling blocks, so
  thresholds cannot yet be calibrated;
- image descriptions are partly caption-derived and must not be treated as
  complete visual understanding;
- literal LaTeX reconstruction is not achieved, even when formulas are
  mathematically equivalent;
- PaddleOCR-VL has real-shape unit coverage but no current end-to-end benchmark.

## Data required before production promotion

The three deterministic cases are regression fixtures, not sufficient evidence
for production. Build the real-stratified tier defined in `CORPUS.md`: at least
30 independent documents and 100 dual-annotated, adjudicated pages. In addition
to the existing matrix, prioritize:

- aligned equations, cases, roots, limits, chemistry, units, and formula-heavy
  tables;
- Chinese mathematical prose and mixed-script inline formulas;
- rotated pages, marginalia, forms, stamps, handwriting, and unreliable hidden
  text layers;
- merged/cross-page tables and formulas inside cells;
- diagrams, plots, screenshots, legends, small labels, and contradictory
  captions;
- 100-500 page documents for page loss, hierarchy, memory, and throughput.

Promotion must be blocked by any regression in Gold CER/WER, display or inline
formula accuracy, table cells, image-fact recall, page coverage, or reading
order. Pairwise Markdown similarity is diagnostic only.

## Reproduction

```powershell
.\scripts\benchmark.ps1 `
  -Profile mineru=hybrid-high,mineru=vlm-engine,docling=standard-accurate `
  -OutputRoot .\benchmarks\runs\matrix-final-20260728 `
  -Execute
```

The local reports are under
`benchmarks/runs/matrix-final-20260728/reports/<case>/comparison.{json,md,html}`.
