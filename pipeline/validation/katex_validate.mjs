import fs from "node:fs";
import { createRequire } from "node:module";

const [inputPath, outputPath, katexPath] = process.argv.slice(2);
if (!inputPath || !outputPath || !katexPath) {
  console.error("usage: katex_validate.mjs input.json output.json katex.min.js");
  process.exit(2);
}
const require = createRequire(import.meta.url);
const katex = require(katexPath);
const formulas = JSON.parse(fs.readFileSync(inputPath, "utf8"));
const results = formulas.map((formula) => {
  try {
    katex.renderToString(formula.latex, {
      displayMode: Boolean(formula.display),
      throwOnError: true,
      strict: "warn",
      output: "htmlAndMathml",
    });
    return { id: formula.id, ok: true };
  } catch (error) {
    return { id: formula.id, ok: false, error: String(error?.message ?? error) };
  }
});
fs.writeFileSync(outputPath, JSON.stringify(results, null, 2));

