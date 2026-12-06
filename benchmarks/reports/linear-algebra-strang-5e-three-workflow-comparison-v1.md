# Linear Algebra textbook: three local workflow comparison

Source: `linear-algebra-strang-5e.pdf`, 584 pages, SHA-256 `41c76c777a619da120962dee26e6d61cc4169cd26f5f6d4daf35f49d4a556bb1`.

This report uses a source-derived draft (not human semantic Gold). Values below are structural/source-consistency diagnostics, not OmniDocBench scores.

| Workflow | Run status | Source token similarity | Formula blocks | Table blocks | Image blocks | Page coverage | Elapsed |
|---|---:|---:|---:|---:|---:|---:|---:|
| hybrid-workflow/offline-routed | NEEDS_REVIEW | 0.7841 | 0 | 0 | 2105 | 1.000 | 481.4s |
| paddleocr-vl/paddle-vl-vllm | COMPLETED | 0.6959 | 1762 | 17 | 104 | 1.000 | 1307.0s |
| mineru/pipeline-ocr | NEEDS_REVIEW | 0.4329 | 1806 | 16 | 105 | 1.000 | 3725.3s |

Formula CDM and table TEDS are `NOT_AVAILABLE` because no independently reviewed LaTeX/HTML Gold exists for this book.
MinerU `hybrid-high` timed out before writing predictions; see the JSON failure evidence and do not interpret it as a quality score.
