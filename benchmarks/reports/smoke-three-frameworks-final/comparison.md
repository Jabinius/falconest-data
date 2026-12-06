# Recognition comparison

- Source SHA-256: `2d0477d2e0bce847f3edfdd8139f163ade37db08da86c99700561c10b9235bd9`
- CER/WER is reported only when human-verified gold text exists.

## Runs

| Run | Framework | Mode | Words | Formulas | Formula parse | Seconds |
|---|---|---|---:|---:|---:|---:|
| 20260724T125132Z-source-mineru-hybrid-high-19db2094 | mineru 3.4.4 | hybrid-high | 33 | 1 | 1.0 | 33.281 |
| docling-smoke-formula | docling 2.114.0 | standard-accurate | 21 | 0 | None | 15.657 |
| paddleocr-vl15-smoke-fixed | paddleocr-vl 3.4.0 | paddle-vl | 73 | 1 | 1.0 | 14.250 |

## Pairwise differences

| Left | Right | Markdown similarity | Word delta | Formula delta | Time ratio |
|---|---|---:|---:|---:|---:|
| 20260724T125132Z-source-mineru-hybrid-high-19db2094 | docling-smoke-formula | 0.688 | -12 | -1 | 0.470 |
| 20260724T125132Z-source-mineru-hybrid-high-19db2094 | paddleocr-vl15-smoke-fixed | 0.275 | 40 | 0 | 0.428 |
| docling-smoke-formula | paddleocr-vl15-smoke-fixed | 0.420 | 52 | 1 | 0.910 |
