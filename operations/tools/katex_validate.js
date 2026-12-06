"use strict";

const fs = require("node:fs");
const path = require("node:path");

const katex = require(
  path.resolve(__dirname, "../pipeline/export/vendor/katex/katex.min.js"),
);

const input = JSON.parse(fs.readFileSync(0, "utf8"));
if (!Array.isArray(input)) {
  throw new TypeError("Expected a JSON array on stdin.");
}

const results = input.map((item, index) => {
  const id = item && item.id != null ? String(item.id) : String(index);
  const latex = item && item.latex != null ? String(item.latex) : "";
  try {
    const rendered = katex.renderToString(latex, {
      displayMode: true,
      output: "htmlAndMathml",
      strict: "error",
      throwOnError: true,
      trust: false,
    });
    return {
      id,
      valid: true,
      error: null,
      rendered_length: rendered.length,
    };
  } catch (error) {
    return {
      id,
      valid: false,
      error: error instanceof Error ? error.message : String(error),
      rendered_length: 0,
    };
  }
});

process.stdout.write(`${JSON.stringify({
  katex_version: katex.version,
  count: results.length,
  results,
})}\n`);
