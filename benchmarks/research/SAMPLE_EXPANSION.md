# Sample expansion plan

The existing three synthetic cases are necessary regression fixtures but are not
rich enough for capability claims. The next frozen corpus contains at least 40
independent documents, 120 adjudicated pages, and four complete 100-500 page
documents. Development and holdout sources must be disjoint by publisher,
template, and document family.

## Implemented public frozen corpora

As of 2026-07-29, two complementary public corpora are fixed locally:

- OmniDocBench revision
  `aa1ee96d106dbe53d0ae59474d75c6e6d9b53fec`: 120 unique annotated
  pages, split into 70 development and 50 frozen holdout pages. The selected
  equation-hard, layout-hard and table-hard strata each contain 18 pages.
  All 120 source images pass decoded embedded-pixel identity checks after being
  wrapped as one-page PDFs; 12 pages also pass a predeclared Poppler rendering
  compatibility audit.
- olmOCR-bench revision
  `54a96a6fb6a2bd3b297e59869491db4d3625b711`: 21 original one-page
  PDFs, exactly three from each of seven difficult categories, split into 14
  development and 7 frozen holdout PDFs. The subset contains 301 fact tests:
  191 development tests and 110 holdout tests. Development coverage includes
  61 math, 31 table, 17 reading-order, 51 text-presence and 31
  text-absence tests.

The frozen olmOCR holdout ID digest is
`debf55e26e47ea410f3a364aa8ca8be9db8567f99efd054a8158accb1404c4ff`.
Its PDFs are downloaded and hashed, but conversion is programmatically locked
until routing and fusion policy freeze.

This 141-page public corpus is already rich enough to falsify synthetic-only
claims. It is not sufficient for a universal 100% claim: the custom
publisher-disjoint corpus, complete long documents, font/style Gold, image
identity Gold and cross-page tables below remain required.

The current quantitative 19-axis gap audit is stored in
`benchmarks/reports/pdf-sample-coverage-gap-20260730.json`. The fixed
OmniDocBench development conversion now has 70/70 prediction files after a
byte-identical Windows short-path recovery, but the pinned official evaluator
has not produced metrics because Docker API access is blocked. Prediction-file
completeness is not counted as accuracy, and the frozen 50-page holdout remains
unused.

## Page-level quotas

Quotas overlap intentionally; one page may satisfy several axes.

| Axis | Minimum pages |
|---|---:|
| Chinese / English / mixed-script | 30 / 30 / 30 |
| Traditional Chinese and non-CJK multilingual | 15 / 15 |
| Native text / scan / unreliable hidden text / photograph / hybrid | 30 / 30 / 20 / 20 / 20 |
| Single column / regular multi-column / asymmetric or sidebar | 20 / 25 / 20 |
| Rotation, skew, warp, shadow, blur, low DPI, JPEG damage | 30 |
| Inline and display math | 45 |
| Aligned equations, cases, matrices, roots, limits, tensors | 20 |
| Chemistry, units, unusual Unicode math, right-to-left math | 12 |
| Simple, merged/nested, formula-in-cell, cross-page tables | 40 |
| Photo, diagram, flowchart, plot, screenshot, seal, handwritten region | 40 |
| Forms, checkboxes, signatures, marginalia, footnotes | 25 |
| Font/style/link fidelity and selectable spans | 30 |
| Hidden/off-page/transparent text and prompt-injection-like content | 15 |

## Document types

Include academic papers, textbooks, exams, financial reports, annual reports,
contracts, standards, patents, manuals, newspapers, magazines, slides, forms,
invoices, historical scans, medical/scientific reports, and software/UI
screenshots embedded in PDF.

## External evidence

- OmniDocBench v1.7 supplies diverse page-level text, layout, formula, table and
  reading-order annotations.
- olmOCR-bench supplies thousands of targeted pass/fail unit tests for difficult
  PDFs.
- The mathematical formula parser benchmark supplies synthetic formula
  variations and parser comparisons.
- MPDocBench-Parse is reserved for document-level evaluation when its public
  dataset and evaluation code are available under usable terms.

Public data is version-locked and never silently mixed with custom holdout data.
Custom pages receive two independent annotations plus adjudication. A small
`qualification` split is used to measure annotator agreement before Gold work.

## Frozen split

- Development: 70 pages from at least 24 documents.
- Frozen holdout: 50 pages from at least 16 other documents.
- Long-document: four complete files, including one formula-heavy textbook, one
  bilingual report, one scan-heavy archive, and one cross-page-table-heavy
  report.

The holdout manifest stores source SHA-256, page indices and annotation hashes.
Predictions are generated before Gold is decrypted or mounted into the runner.
