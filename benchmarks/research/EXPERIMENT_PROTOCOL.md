# PDF-to-rich-text exploratory experiment protocol

Updated: 2026-07-29

## Objective and non-negotiable interpretation of 100%

The objective is a local, reproducible PDF-to-rich-text system whose compute and
latency are bounded. "100%" is reported only for a named, immutable evaluation
set and means all required gates pass. It never means that arbitrary future PDFs
are guaranteed to parse perfectly.

A page, block, table cell, formula, image asset, style span, or relation that is
missing, silently skipped, decoded with replacement characters, or copied from
Gold into a prediction is a failure. Abstention and `requires_review` are useful
operational states, but they are not automatic successes.

## Data separation

- `synthetic-unit`: deterministic fixtures used for fast regression only.
- `development`: public and private real pages used to develop routing and
  repair rules.
- `frozen-holdout`: source hashes and Gold are frozen before final evaluation.
  Gold is not exposed to framework prompts, routing, post-processing, or repair.
- `long-document`: complete 100-500 page files for page coverage, hierarchy,
  cross-page continuity, memory, and throughput.

Every custom real page is independently annotated by two people and adjudicated.
Public annotations are retained with dataset version, license, source URL, and
hash. Any manual correction after prediction is reported separately as
human-assisted workflow accuracy.

## Fixed execution conditions

Each candidate receives the identical input bytes. Record:

- framework, package, model and model-weight revisions;
- prompt/template hash and every inference option;
- OS, Python, CUDA, driver, GPU, CPU and RAM;
- page raster DPI and preprocessing;
- wall-clock time, peak GPU memory, peak RAM and output bytes;
- network state (production inference must be offline);
- exit status, retry count, skipped pages and error text.

Warm-up is run once and excluded. At least three measured repetitions are used
for short samples; median and p95 are reported. Long-document experiments run
once after a successful smoke test. A candidate exceeding 150% of the baseline
latency or memory is a warning unless its quality gain is material.

## Required quality gates

1. Source and page integrity: source SHA-256 matches, page count is exact, and
   page indices are consecutive.
2. Encoding: UTF-8 round-trip succeeds; no U+FFFD, NUL, invalid surrogate,
   mojibake signature, or unexpected control character appears.
3. Text: CER, WER, punctuation, script/language coverage, and text-style spans.
4. Structure: block recall/precision, reading order, heading hierarchy, lists,
   footnotes, captions, marginalia, and cross-page merge/split decisions.
5. Formula: inline and display recall, literal LaTeX, canonical semantics, CDM
   render similarity, matrices/alignment/cases, units and chemistry.
6. Table: cell text, row/column count, row/column spans, header scope, formulas
   in cells, nested tables, and cross-page continuation.
7. Visual assets: asset recall, crop IoU, binary/perceptual identity where
   extractable, caption linkage, required-fact recall, forbidden-fact hits, and
   optional SVG/chart structure.
8. Rich text: HTML DOM validity, local asset references, style fidelity,
   selectable/copyable segments, MathML/LaTeX fallback, and offline rendering.
9. Operational: deterministic output, no hidden network calls, bounded resource
   use, cross-platform packaging, and complete provenance.

The aggregate score is diagnostic. Promotion is blocked by any required gate
failure, even if a weighted average improves.

## Experiment stages

1. Run every framework alone without Gold-derived repair.
2. Characterize per-stratum failure modes and calibrate confidence on
   development data only.
3. Route at page/block level using observable source features and confidence.
4. For uncertain blocks, run an independent specialist or a second parser.
5. Fuse candidates while retaining every raw value and provenance.
6. Apply only deterministic, auditable repairs that are valid independent of
   the evaluation sample.
7. Render HTML and compare both structure and page screenshots.
8. Run frozen holdout once. Any subsequent tuning creates a new holdout round.

## Target architecture

The working hypothesis is a cascade, not a single universal parser:

- deterministic native-PDF extraction first for glyphs, fonts, vectors, tags,
  links and embedded assets;
- layout detector and reading-order graph;
- OCR/VLM only for scanned, damaged or structurally ambiguous regions;
- dedicated formula, table and figure/chart recognizers;
- block-level consensus, confidence and contradiction checks;
- a lossless intermediate document graph rendered to JSON, HTML, Markdown,
  plain natural-language narration, DOCX and other formats.

Natural-language narration is derived output. It must not overwrite the factual
text, formula, table, image, coordinate, style, or provenance layers.
