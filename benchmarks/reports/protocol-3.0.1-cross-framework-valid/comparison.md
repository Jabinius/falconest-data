# Recognition comparison

- Source SHA-256: `cc8902c23e2791bbe72d7192e21b2b67555b05db4a67e64bc37237c0b2a68cf7`
- CER/WER is reported only when human-verified gold text exists.

## Runs

| Run | Framework | Mode | Words | Formulas | Formula parse | Seconds |
|---|---|---|---:|---:|---:|---:|
| protocol-3.0.1-mineru-hybrid-real-2 | mineru 3.4.4 | hybrid-high | 4068 | 453 | 0.9801324503311258 | 144.500 |
| protocol-3.0.1-docling-accurate-real-2 | docling 2.114.0 | standard-accurate | 4872 | 51 | 0.7450980392156863 | 321.125 |

## Pairwise differences

| Left | Right | Markdown similarity | Word delta | Formula delta | Time ratio |
|---|---|---:|---:|---:|---:|
| protocol-3.0.1-mineru-hybrid-real-2 | protocol-3.0.1-docling-accurate-real-2 | 0.266 | 804 | -402 | 2.222 |
