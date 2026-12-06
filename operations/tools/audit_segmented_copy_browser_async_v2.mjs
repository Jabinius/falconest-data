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
const auditScript = fileURLToPath(import.meta.url);
const candidates = [
  { browser: "Google Chrome", executable: "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" },
  { browser: "Microsoft Edge", executable: "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" },
].filter((item) => fs.existsSync(item.executable));
assert.equal(candidates.length, 2);

const root = path.dirname(input);
const server = http.createServer((request, response) => {
  const pathname = decodeURIComponent(new URL(request.url, "http://127.0.0.1").pathname);
  const relative = pathname === "/" ? path.basename(input) : pathname.replace(/^\/+/, "");
  const requested = path.resolve(root, relative);
  if (!requested.startsWith(`${root}${path.sep}`) || !fs.existsSync(requested)) {
    response.writeHead(404).end("not found");
    return;
  }
  response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
  fs.createReadStream(requested).pipe(response);
});
await new Promise((resolve, reject) => {
  server.once("error", reject);
  server.listen(0, "127.0.0.1", resolve);
});
const address = server.address();
assert.ok(address && typeof address === "object");
const origin = `http://127.0.0.1:${address.port}`;
const url = `${origin}/${encodeURIComponent(path.basename(input))}`;
const browsers = [];

try {
  for (const candidate of candidates) {
    const browser = await chromium.launch({ executablePath: candidate.executable, headless: true });
    const context = await browser.newContext();
    await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin });
    const page = await context.newPage();
    const pageErrors = [];
    const consoleErrors = [];
    const externalRequests = [];
    page.on("pageerror", (error) => pageErrors.push(String(error)));
    page.on("console", (message) => {
      if (message.type() === "error") consoleErrors.push(message.text());
    });
    page.on("request", (request) => {
      const requestUrl = request.url();
      if (!requestUrl.startsWith(origin) && !requestUrl.startsWith("data:")) {
        externalRequests.push(requestUrl);
      }
    });
    await page.goto(url, { waitUntil: "load", timeout: 30_000 });
    const structure = await page.evaluate(() => ({
      blocks: document.querySelectorAll(".document-block").length,
      buttons: document.querySelectorAll(".document-block > .block-toolbar > .block-copy").length,
      reviewBlocks: document.querySelectorAll('[data-requires-review="true"]').length,
      replacementCharacters: (document.documentElement.textContent.match(/\uFFFD/g) || []).length,
    }));
    assert.equal(structure.blocks, structure.buttons);
    assert.equal(structure.replacementCharacters, 0);
    const block = page.locator(".document-block").first();
    const expected = await block.evaluate((element) => ({
      plain: element.dataset.copyText || element.querySelector(".block-content")?.innerText || "",
      html: element.querySelector(".block-content")?.innerHTML || "",
    }));
    await page.locator(".document-block > .block-toolbar > .block-copy").first().click();
    await page.waitForFunction(() => /^(已复制|复制失败)$/.test(document.querySelector(".block-copy")?.textContent || ""));
    const buttonText = await page.locator(".document-block > .block-toolbar > .block-copy").first().textContent();
    assert.equal(buttonText, "已复制");
    const clipboard = await page.evaluate(async () => {
      const plain = await navigator.clipboard.readText();
      const items = await navigator.clipboard.read();
      const types = [...new Set(items.flatMap((item) => item.types))].sort();
      let html = null;
      for (const item of items) {
        if (item.types.includes("text/html")) html = await (await item.getType("text/html")).text();
      }
      return { plain, html, types };
    });
    assert.equal(clipboard.plain, expected.plain);
    assert.equal(clipboard.html, expected.html);
    assert.deepEqual(clipboard.types, ["text/html", "text/plain"]);
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);
    assert.deepEqual(externalRequests, []);
    browsers.push({
      ...candidate,
      version: await browser.version(),
      status: "PASSED",
      structure,
      clipboard: {
        exactPlain: true,
        exactHtml: true,
        types: clipboard.types,
        plainBytes: Buffer.byteLength(clipboard.plain, "utf8"),
        htmlBytes: Buffer.byteLength(clipboard.html, "utf8"),
      },
      pageErrors,
      consoleErrors,
      externalRequests,
    });
    await context.close();
    await browser.close();
  }
} finally {
  await new Promise((resolve) => server.close(resolve));
}

const result = {
  schema_version: "segmented-copy-async-v2",
  status: browsers.length === 2 && browsers.every((item) => item.status === "PASSED") ? "PASSED" : "FAILED",
  audit: "SEGMENTED_COPY_ASYNC_COMPLETION_REAL_BROWSER_CONTRACT",
  input,
  input_sha256: sha256(input),
  audit_script: path.relative(process.cwd(), auditScript).replaceAll("\\", "/"),
  audit_script_sha256: sha256(auditScript),
  host_platform: `${process.platform}-${process.arch}`,
  browsers,
  gates: {
    chrome_and_edge: browsers.length === 2,
    every_block_has_copy_control: browsers.every((item) => item.structure.blocks === item.structure.buttons),
    async_completion_observed: browsers.every((item) => item.clipboard.exactPlain && item.clipboard.exactHtml),
    no_unicode_replacement_character: browsers.every((item) => item.structure.replacementCharacters === 0),
    no_external_requests: browsers.every((item) => item.externalRequests.length === 0),
    no_page_or_console_errors: browsers.every((item) => item.pageErrors.length === 0 && item.consoleErrors.length === 0),
  },
  claim_boundary: "This Windows Chrome/Edge test waits for asynchronous copy completion and reads real plain/HTML clipboard payloads. It does not prove macOS, Linux, semantic correctness, or every desktop paste target.",
};
fs.mkdirSync(path.dirname(output), { recursive: true });
fs.writeFileSync(output, `${JSON.stringify(result, null, 2)}\n`, "utf8");
console.log(JSON.stringify({ status: result.status, browsers: browsers.map((item) => item.browser), gates: result.gates }));
if (result.status !== "PASSED" || Object.values(result.gates).some((value) => !value)) process.exitCode = 1;
