# Natural-language transcription extension

This additive extension is compatible with output protocol 3.0.1. It does not
modify the immutable 3.0.1 release files.

Each block may contain:

```json
{
  "natural_language": {
    "text": "A faithful narration of this block.",
    "source": "extracted | derived | model | caption | unavailable",
    "complete": true,
    "requires_review": false
  }
}
```

Text-bearing blocks may also contain `inline_formulas`, an ordered array of the
exact LaTeX strings found in the block Markdown. Inline mathematics therefore
remains machine-checkable instead of being buried inside prose.

When a deterministic, high-confidence formula repair is applied, the formula
block retains the original in `latex_source` and records the rule names in
`formula_repairs`. Repaired formulas remain reviewable and never erase the
recognizer output.

The extension follows two invariants:

1. Natural-language narration never replaces the extracted fact layer (`text`,
   `latex`, `table`, `image`, bounding box, and provenance).
2. Missing visual semantics are stated explicitly and set
   `requires_review=true`; the pipeline must not invent an image description.

`document.md` remains the loss-minimizing fact representation. `document.txt`
uses the natural-language layer for accessible and LLM-ready transcription.
Formula narration that cannot be verbalized conservatively retains its LaTeX and
is marked for review. Image narration may combine a verified caption, model
description, and embedded OCR text while preserving their provenance separately.
