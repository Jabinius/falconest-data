import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import process from "node:process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";


function argument(name) {
  const index = process.argv.indexOf(name);
  if (index < 0 || index + 1 >= process.argv.length) throw new Error(`missing ${name}`);
  return process.argv[index + 1];
}

function sha256(filePath) {
  return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

const input = path.resolve(argument("--input"));
const output = path.resolve(argument("--output"));
const playwrightModule = process.env.FALCONEST_PLAYWRIGHT;
if (!playwrightModule) throw new Error("FALCONEST_PLAYWRIGHT is required");
const require = createRequire(import.meta.url);
const { chromium } = require(playwrightModule);
const playwrightVersion = JSON.parse(fs.readFileSync(path.join(path.dirname(playwrightModule), "package.json"), "utf8")).version;
const auditScript = fileURLToPath(import.meta.url);
const candidates = [
  { name: "Google Chrome", executable: "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" },
  { name: "Microsoft Edge", executable: "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" },
];
assert.ok(candidates.every((item) => fs.existsSync(item.executable)));

const root = path.dirname(input);
const mime = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".woff": "font/woff", ".woff2": "font/woff2" };
const targetHtml = `<!doctype html><meta charset="utf-8"><title>Clipboard target</title><textarea id="plain"></textarea><div id="rich" contenteditable="true"></div>`;
const server = http.createServer((request, response) => {
  const url = new URL(request.url, "http://127.0.0.1");
  if (url.pathname === "/clipboard-target") {
    response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }).end(targetHtml);
    return;
  }
  const relative = decodeURIComponent(url.pathname).replace(/^\/+/, "") || path.basename(input);
  const requested = path.resolve(root, relative);
  if (!requested.startsWith(`${root}${path.sep}`) || !fs.existsSync(requested) || !fs.statSync(requested).isFile()) {
    response.writeHead(404).end("not found");
    return;
  }
  response.writeHead(200, { "content-type": mime[path.extname(requested)] || "application/octet-stream", "cache-control": "no-store" });
  fs.createReadStream(requested).pipe(response);
});
await new Promise((resolve, reject) => {
  server.once("error", reject);
  server.listen(0, "127.0.0.1", resolve);
});
const address = server.address();
assert.ok(address && typeof address === "object");
const origin = `http://127.0.0.1:${address.port}`;
const sourceUrl = `${origin}/${encodeURIComponent(path.basename(input))}`;
const targetUrl = `${origin}/clipboard-target`;

async function signature(locator) {
  return locator.evaluate((element) => ({
    normalizedText: (element.innerText || "").replace(/\s+/g, " ").trim(),
    tags: [...element.querySelectorAll("*")].map((node) => node.tagName.toLowerCase()),
    tables: [...element.querySelectorAll("table")].map((table) => ({
      rows: table.rows.length,
      cells: [...table.rows].map((row) => row.cells.length),
      text: (table.innerText || "").replace(/\s+/g, " ").trim(),
    })),
    katex: element.querySelectorAll(".katex").length,
    images: element.querySelectorAll("img").length,
  }));
}

async function runDirection(sourceCandidate, targetCandidate) {
  const sourceBrowser = await chromium.launch({ executablePath: sourceCandidate.executable, headless: true, args: ["--disable-background-networking"] });
  const targetBrowser = await chromium.launch({ executablePath: targetCandidate.executable, headless: true, args: ["--disable-background-networking"] });
  try {
    const sourceContext = await sourceBrowser.newContext();
    await sourceContext.grantPermissions(["clipboard-read", "clipboard-write"], { origin });
    const targetContext = await targetBrowser.newContext();
    const sourcePage = await sourceContext.newPage();
    const targetPage = await targetContext.newPage();
    const errors = [];
    for (const page of [sourcePage, targetPage]) page.on("pageerror", (error) => errors.push(String(error)));
    await sourcePage.goto(sourceUrl, { waitUntil: "load" });
    await targetPage.goto(targetUrl, { waitUntil: "load" });

    const blockTypes = ["paragraph", "table", "formula"];
    const transfers = [];
    for (const blockType of blockTypes) {
      const block = sourcePage.locator(`.document-block[data-block-type="${blockType}"]`).first();
      assert.equal(await block.count(), 1, `missing ${blockType} block`);
      const expectedPlain = await block.getAttribute("data-copy-text");
      const expectedSignature = await signature(block.locator(":scope > .block-content"));
      const copyButton = block.locator(":scope > .block-toolbar > .block-copy");

      await copyButton.click();
      await targetPage.locator("#plain").fill("");
      await targetPage.locator("#plain").focus();
      await targetPage.keyboard.press("Control+V");
      const pastedPlain = await targetPage.locator("#plain").inputValue();
      assert.equal(pastedPlain, expectedPlain);

      await copyButton.click();
      await targetPage.locator("#rich").evaluate((element) => { element.innerHTML = ""; element.focus(); });
      await targetPage.keyboard.press("Control+V");
      const actualSignature = await signature(targetPage.locator("#rich"));
      assert.equal(actualSignature.normalizedText, expectedSignature.normalizedText);
      assert.deepEqual(actualSignature.tables, expectedSignature.tables);
      assert.equal(actualSignature.katex, expectedSignature.katex);
      assert.equal(actualSignature.images, expectedSignature.images);
      const richHtmlBytes = await targetPage.locator("#rich").evaluate((element) => new TextEncoder().encode(element.innerHTML).length);
      assert.ok(richHtmlBytes > 0);
      transfers.push({
        blockType,
        plainExact: true,
        richNormalizedTextExact: true,
        tableStructureExact: true,
        katexNodeCountExact: true,
        imageCountExact: true,
        plainBytes: Buffer.byteLength(pastedPlain, "utf8"),
        richHtmlBytes,
        expectedSignature,
        actualSignature,
      });
    }
    assert.deepEqual(errors, []);
    await sourceContext.close();
    await targetContext.close();
    return {
      source: sourceCandidate.name,
      sourceVersion: await sourceBrowser.version(),
      target: targetCandidate.name,
      targetVersion: await targetBrowser.version(),
      separateBrowserProcesses: true,
      transfers,
      pageErrors: errors,
      status: "PASSED",
    };
  } finally {
    await targetBrowser.close();
    await sourceBrowser.close();
  }
}

const directions = [];
try {
  directions.push(await runDirection(candidates[0], candidates[1]));
  directions.push(await runDirection(candidates[1], candidates[0]));
} finally {
  await new Promise((resolve) => server.close(resolve));
}

const report = {
  schema_version: "1.0",
  status: "PASSED",
  audit: "CROSS_BROWSER_SYSTEM_CLIPBOARD_HANDOFF",
  host_platform: `${process.platform}-${process.arch}`,
  playwright_version: playwrightVersion,
  input: input.replaceAll("\\", "/"),
  input_sha256: sha256(input),
  audit_script: auditScript.replaceAll("\\", "/"),
  audit_script_sha256: sha256(auditScript),
  directions,
  gates: {
    bidirectional_chrome_edge: directions.length === 2,
    separate_browser_processes: directions.every((item) => item.separateBrowserProcesses),
    paragraph_table_formula_covered: directions.every((item) => item.transfers.map((transfer) => transfer.blockType).join(",") === "paragraph,table,formula"),
    system_plain_text_exact: directions.every((item) => item.transfers.every((transfer) => transfer.plainExact)),
    rich_dom_semantics_preserved: directions.every((item) => item.transfers.every((transfer) => transfer.richNormalizedTextExact && transfer.tableStructureExact && transfer.katexNodeCountExact && transfer.imageCountExact)),
    no_page_errors: directions.every((item) => item.pageErrors.length === 0),
  },
  claim_boundary: "This proves bidirectional system-clipboard handoff between separate headless Chrome and Edge processes on one Windows host for paragraph, table, and formula blocks from one audited 100-page artifact. Rich HTML is compared by normalized text and structural signatures because paste engines may serialize equivalent DOM differently. It does not prove Microsoft Word, email clients, macOS, or arbitrary documents.",
};
fs.mkdirSync(path.dirname(output), { recursive: true });
fs.writeFileSync(output, `${JSON.stringify(report, null, 2)}\n`, "utf8");
console.log(JSON.stringify({ output, status: report.status, directions: directions.map((item) => `${item.source}->${item.target}`), gates: report.gates }));
if (Object.values(report.gates).some((value) => !value)) process.exitCode = 1;
