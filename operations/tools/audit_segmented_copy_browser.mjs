import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import process from "node:process";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";


function argument(name) {
  const index = process.argv.indexOf(name);
  if (index < 0 || index + 1 >= process.argv.length) {
    throw new Error(`missing required argument: ${name}`);
  }
  return process.argv[index + 1];
}

function optionalArgument(name, fallback) {
  const index = process.argv.indexOf(name);
  return index >= 0 && index + 1 < process.argv.length ? process.argv[index + 1] : fallback;
}

function sha256(filePath) {
  return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

const input = path.resolve(argument("--input"));
const output = path.resolve(argument("--output"));
const playwrightModule = process.env.FALCONEST_PLAYWRIGHT;
if (!playwrightModule) throw new Error("FALCONEST_PLAYWRIGHT must point to playwright/index.js");
const require = createRequire(import.meta.url);
const { chromium, firefox, webkit } = require(playwrightModule);
const playwrightVersion = JSON.parse(
  fs.readFileSync(path.join(path.dirname(playwrightModule), "package.json"), "utf8"),
).version;
const auditScript = fileURLToPath(import.meta.url);
const profile = optionalArgument("--profile", "windows");
const browserCandidates = profile === "linux"
  ? [
      { name: "Playwright Chromium", engine: "chromium", launcher: chromium },
      { name: "Playwright Firefox", engine: "firefox", launcher: firefox },
      { name: "Playwright WebKit", engine: "webkit", launcher: webkit },
    ]
  : [
      { name: "Google Chrome", engine: "chromium", launcher: chromium, executable: "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" },
      { name: "Microsoft Edge", engine: "chromium", launcher: chromium, executable: "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" },
    ].filter((candidate) => fs.existsSync(candidate.executable));
assert.ok(profile === "linux" ? browserCandidates.length === 3 : browserCandidates.length >= 2, `required browsers are unavailable for profile ${profile}`);

const servedRoot = path.dirname(input);
const mimeTypes = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff": "font/woff", ".woff2": "font/woff2", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg" };
const server = http.createServer((request, response) => {
  const pathname = decodeURIComponent(new URL(request.url, "http://127.0.0.1").pathname);
  const relative = pathname === "/" ? path.basename(input) : pathname.replace(/^\/+/, "");
  const requested = path.resolve(servedRoot, relative);
  if (!requested.startsWith(`${servedRoot}${path.sep}`) || !fs.existsSync(requested) || !fs.statSync(requested).isFile()) {
    response.writeHead(404).end("not found");
    return;
  }
  response.writeHead(200, { "content-type": mimeTypes[path.extname(requested).toLowerCase()] || "application/octet-stream", "cache-control": "no-store" });
  fs.createReadStream(requested).pipe(response);
});
await new Promise((resolve, reject) => {
  server.once("error", reject);
  server.listen(0, "127.0.0.1", resolve);
});
const serverAddress = server.address();
assert.ok(serverAddress && typeof serverAddress === "object");
const localOrigin = `http://127.0.0.1:${serverAddress.port}`;
const localAuditUrl = `${localOrigin}/${encodeURIComponent(path.basename(input))}`;

const richClipboardInit = () => {
  window.__falconestClipboardWrites = [];
  class AuditClipboardItem {
    constructor(items) { this.items = items; }
  }
  Object.defineProperty(window, "ClipboardItem", { configurable: true, value: AuditClipboardItem });
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: {
      async write(items) {
        for (const item of items) {
          const payload = {};
          for (const [mime, value] of Object.entries(item.items)) {
            const blob = await value;
            payload[mime] = await blob.text();
          }
          window.__falconestClipboardWrites.push(payload);
        }
      },
      async writeText(text) {
        window.__falconestClipboardWrites.push({ "text/plain": text });
      },
    },
  });
};

const fallbackClipboardInit = () => {
  window.__falconestFallbackWrites = [];
  Object.defineProperty(window, "ClipboardItem", { configurable: true, value: undefined });
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
  Document.prototype.execCommand = function(command) {
    if (command !== "copy") return false;
    const active = document.activeElement;
    window.__falconestFallbackWrites.push(active && "value" in active ? active.value : "");
    return true;
  };
};

async function auditBrowser(candidate) {
  const browser = await candidate.launcher.launch({
    ...(candidate.executable ? { executablePath: candidate.executable } : {}),
    headless: true,
    ...(candidate.engine === "chromium" ? { args: ["--allow-file-access-from-files", "--disable-background-networking"] } : {}),
  });
  try {
    const context = await browser.newContext();
    await context.addInitScript(richClipboardInit);
    const page = await context.newPage();
    const pageErrors = [];
    const consoleErrors = [];
    const externalRequests = [];
    page.on("pageerror", (error) => pageErrors.push(String(error)));
    page.on("console", (message) => {
      if (message.type() === "error") consoleErrors.push(message.text());
    });
    page.on("request", (request) => {
      if (/^https?:/i.test(request.url())) externalRequests.push(request.url());
    });
    await page.goto(pathToFileURL(input).href, { waitUntil: "load", timeout: 30_000 });

    const structure = await page.evaluate(() => {
      const blocks = [...document.querySelectorAll(".document-block")];
      const buttons = [...document.querySelectorAll(".document-block > .block-toolbar > .block-copy")];
      const selected = blocks.filter((block) => !block.classList.contains("suppressed-evidence"));
      const blockTypes = [...new Set(blocks.map((block) => block.dataset.blockType))].sort();
      const representativeIndexes = [];
      for (const type of blockTypes) {
        representativeIndexes.push(blocks.findIndex((block) => block.dataset.blockType === type));
      }
      const nonAsciiIndex = blocks.findIndex((block) => /[^\x00-\x7f]/.test(block.dataset.copyText || ""));
      if (nonAsciiIndex >= 0) representativeIndexes.push(nonAsciiIndex);
      const formulaPresentationGaps = blocks
        .filter((block) => block.dataset.blockType === "formula")
        .map((block) => ({
          id: block.dataset.blockId || null,
          page: block.dataset.page || block.closest("[data-page]")?.dataset.page || null,
          renderedKatex: block.querySelectorAll(".katex").length,
          visualFallbacks: block.querySelectorAll(".formula-visual-fallback").length,
          copyText: (block.dataset.copyText || "").slice(0, 240),
        }))
        .filter((item) => item.renderedKatex + item.visualFallbacks !== 1);
      return {
        schema: document.querySelector('meta[name="falconest-output-schema"]')?.content || "",
        blocks: blocks.length,
        selectedBlocks: selected.length,
        suppressedBlocks: blocks.length - selected.length,
        buttons: buttons.length,
        blockTypes,
        representativeIndexes: [...new Set(representativeIndexes)],
        replacementCharacters: document.documentElement.textContent.split("\ufffd").length - 1,
        formulaBlocks: blocks.filter((block) => block.dataset.blockType === "formula").length,
        renderedKatex: document.querySelectorAll(".katex").length,
        formulaVisualFallbacks: document.querySelectorAll(".formula-visual-fallback").length,
        formulaPresentationGaps,
        reviewOnlyCopyBlocks: blocks.filter((block) => block.dataset.copyConfidence === "review-only").length,
        fallbackImagesComplete: [...document.querySelectorAll(".formula-visual-fallback img")]
          .every((image) => image.complete && image.naturalWidth > 0 && image.naturalHeight > 0),
      };
    });
    assert.equal(structure.schema, "3.0.1");
    assert.ok(structure.blocks > 0);
    assert.equal(structure.buttons, structure.blocks);
    assert.equal(structure.replacementCharacters, 0);
    assert.equal(structure.reviewOnlyCopyBlocks, structure.formulaVisualFallbacks);
    assert.equal(structure.fallbackImagesComplete, true);

    const copies = [];
    for (const index of structure.representativeIndexes) {
      const expected = await page.locator(".document-block").nth(index).evaluate((block) => ({
        id: block.dataset.blockId,
        type: block.dataset.blockType,
        plain: block.dataset.copyText || block.querySelector(".block-content")?.innerText || "",
        html: block.querySelector(".block-content")?.innerHTML || "",
      }));
      const before = await page.evaluate(() => window.__falconestClipboardWrites.length);
      const button = page.locator(".document-block").nth(index).locator(":scope > .block-toolbar > .block-copy");
      await button.click();
      await page.waitForFunction((count) => window.__falconestClipboardWrites.length > count, before);
      const actual = await page.evaluate(() => window.__falconestClipboardWrites.at(-1));
      assert.deepEqual(Object.keys(actual).sort(), ["text/html", "text/plain"]);
      assert.equal(actual["text/plain"], expected.plain);
      assert.equal(actual["text/html"], expected.html);
      await assert.doesNotReject(async () => assert.match(await button.textContent(), /^已复制|复制本段$/));
      copies.push({
        id: expected.id,
        type: expected.type,
        plainBytes: Buffer.byteLength(actual["text/plain"], "utf8"),
        htmlBytes: Buffer.byteLength(actual["text/html"], "utf8"),
        exactPlainMatch: true,
        exactHtmlMatch: true,
      });
    }
    await context.close();

    const fallbackContext = await browser.newContext();
    await fallbackContext.addInitScript(fallbackClipboardInit);
    const fallbackPage = await fallbackContext.newPage();
    await fallbackPage.goto(pathToFileURL(input).href, { waitUntil: "load", timeout: 30_000 });
    const fallbackExpected = await fallbackPage.locator(".document-block").first().getAttribute("data-copy-text");
    await fallbackPage.locator(".document-block > .block-toolbar > .block-copy").first().click();
    await fallbackPage.waitForFunction(() => window.__falconestFallbackWrites.length === 1);
    const fallbackActual = await fallbackPage.evaluate(() => window.__falconestFallbackWrites[0]);
    assert.equal(fallbackActual, fallbackExpected);
    await fallbackContext.close();

    const actualContext = await browser.newContext();
    if (candidate.engine === "chromium") {
      await actualContext.grantPermissions(["clipboard-read", "clipboard-write"], { origin: localOrigin });
    }
    const actualPage = await actualContext.newPage();
    const actualErrors = [];
    actualPage.on("pageerror", (error) => actualErrors.push(String(error)));
    await actualPage.goto(localAuditUrl, { waitUntil: "load", timeout: 30_000 });
    const actualExpected = await actualPage.locator(".document-block").first().evaluate((block) => ({
      plain: block.dataset.copyText || block.querySelector(".block-content")?.innerText || "",
      html: block.querySelector(".block-content")?.innerHTML || "",
    }));
    await actualPage.locator(".document-block > .block-toolbar > .block-copy").first().click();
    let actualClipboard;
    if (candidate.engine === "chromium") {
      actualClipboard = await actualPage.evaluate(async () => {
        const plain = await navigator.clipboard.readText();
        const items = await navigator.clipboard.read();
        const types = [...new Set(items.flatMap((item) => item.types))].sort();
        let html = null;
        for (const item of items) {
          if (item.types.includes("text/html")) html = await (await item.getType("text/html")).text();
        }
        return { method: "clipboard-api-readback", richHtmlSupported: true, plain, html, types };
      });
    } else {
      await actualPage.waitForFunction(() => /^(已复制|复制失败)$/.test(document.querySelector(".block-copy")?.textContent || ""));
      const buttonResult = await actualPage.locator(".document-block > .block-toolbar > .block-copy").first().textContent();
      assert.equal(buttonResult, "已复制");
      await actualPage.evaluate(() => {
        const area = document.createElement("textarea");
        area.id = "falconest-native-paste-audit";
        document.body.appendChild(area);
        area.focus();
      });
      await actualPage.keyboard.press("Control+V");
      const plain = await actualPage.locator("#falconest-native-paste-audit").inputValue();
      actualClipboard = {
        method: "native-copy-and-keyboard-paste",
        richHtmlSupported: false,
        plain,
        html: null,
        types: ["text/plain"],
      };
    }
    assert.equal(actualClipboard.plain, actualExpected.plain);
    if (actualClipboard.richHtmlSupported) {
      assert.equal(actualClipboard.html, actualExpected.html);
      assert.deepEqual(actualClipboard.types, ["text/html", "text/plain"]);
    }
    assert.deepEqual(actualErrors, []);
    await actualContext.close();

    return {
      browser: candidate.name,
      engine: candidate.engine,
      executable: candidate.executable,
      version: await browser.version(),
      status: "PASSED",
      structure,
      representativeRichCopies: copies,
      fallbackPlainCopy: { exactMatch: true, bytes: Buffer.byteLength(fallbackActual, "utf8") },
      actualBrowserClipboard: {
        origin: localOrigin,
        method: actualClipboard.method,
        richHtmlSupported: actualClipboard.richHtmlSupported,
        types: actualClipboard.types,
        exactPlainMatch: true,
        exactHtmlMatch: actualClipboard.richHtmlSupported ? true : null,
        plainBytes: Buffer.byteLength(actualClipboard.plain, "utf8"),
        htmlBytes: actualClipboard.html === null ? null : Buffer.byteLength(actualClipboard.html, "utf8"),
      },
      externalHttpRequests: externalRequests,
      pageErrors,
      consoleErrors,
    };
  } finally {
    await browser.close();
  }
}

const startedAt = new Date().toISOString();
const browsers = [];
try {
  for (const candidate of browserCandidates) browsers.push(await auditBrowser(candidate));
} finally {
  await new Promise((resolve) => server.close(resolve));
}
const result = {
  schema_version: "1.0",
  status: browsers.every((browser) => browser.status === "PASSED") ? "PASSED" : "FAILED",
  audit: "SEGMENTED_COPY_REAL_BROWSER_CONTRACT",
  started_at: startedAt,
  completed_at: new Date().toISOString(),
  execution_profile: profile,
  host_platform: `${process.platform}-${process.arch}`,
  runtime_provenance: {
    playwright_version: playwrightVersion,
    container_image: optionalArgument("--container-image", null),
    container_digest: optionalArgument("--container-digest", null),
    network_mode: optionalArgument("--network-mode", profile === "linux" ? "unrecorded" : "host"),
  },
  audit_script: path.relative(process.cwd(), auditScript).replaceAll("\\", "/"),
  audit_script_sha256: sha256(auditScript),
  input: path.relative(process.cwd(), input).replaceAll("\\", "/"),
  input_sha256: sha256(input),
  input_bytes: fs.statSync(input).size,
  browsers,
  gates: {
    two_installed_browsers: browsers.length >= 2,
    required_browser_engines: profile === "linux"
      ? ["chromium", "firefox", "webkit"].every((engine) => browsers.some((item) => item.engine === engine))
      : browsers.length >= 2,
    every_block_has_copy_control: browsers.every((item) => item.structure.blocks === item.structure.buttons),
    representative_plain_and_html_exact: browsers.every((item) => item.representativeRichCopies.every((copy) => copy.exactPlainMatch && copy.exactHtmlMatch)),
    legacy_plain_fallback_exact: browsers.every((item) => item.fallbackPlainCopy.exactMatch),
    actual_browser_clipboard_plain_exact: browsers.every((item) => item.actualBrowserClipboard.exactPlainMatch),
    actual_browser_clipboard_plain_and_html_exact: browsers
      .filter((item) => item.actualBrowserClipboard.richHtmlSupported)
      .every((item) => item.actualBrowserClipboard.exactPlainMatch && item.actualBrowserClipboard.exactHtmlMatch),
    rich_html_clipboard_capability_recorded: browsers.every((item) => typeof item.actualBrowserClipboard.richHtmlSupported === "boolean"),
    every_formula_block_has_katex_or_source_fallback: browsers.every(
      (item) => item.structure.formulaBlocks === item.structure.renderedKatex + item.structure.formulaVisualFallbacks,
    ),
    every_formula_source_fallback_loaded: browsers.every(
      (item) => item.structure.fallbackImagesComplete,
    ),
    no_unicode_replacement_character: browsers.every((item) => item.structure.replacementCharacters === 0),
    no_external_http_requests: browsers.every((item) => item.externalHttpRequests.length === 0),
    no_page_errors: browsers.every((item) => item.pageErrors.length === 0),
    no_console_errors: browsers.every((item) => item.consoleErrors.length === 0),
  },
  claim_boundary: profile === "linux"
    ? "This real headless-browser behavioral contract runs inside one pinned Linux container using Playwright Chromium, Firefox, and WebKit. Only a PASSED result proves offline file execution, exact injected clipboard payload construction, actual permitted browser clipboard read-back where exposed, plain-text fallback, and complete formula presentation by KaTeX or explicitly labeled source-facsimile fallback for the audited 100-page artifact. It does not prove semantic correctness, a desktop application's paste behavior, macOS, or a second Linux distribution."
    : "This real headless-browser behavioral contract runs on one Windows host using installed Chrome and Edge. Only a PASSED result proves offline file execution, exact injected clipboard payload construction, actual permitted browser clipboard read-back, plain-text fallback, and complete formula presentation by KaTeX or explicitly labeled source-facsimile fallback for the audited 100-page artifact. It does not prove semantic correctness, a desktop application's paste behavior, or macOS/Linux browser compatibility.",
};
result.status = browsers.every((browser) => browser.status === "PASSED")
  && Object.values(result.gates).every(Boolean)
  ? "PASSED"
  : "FAILED";
fs.mkdirSync(path.dirname(output), { recursive: true });
fs.writeFileSync(output, `${JSON.stringify(result, null, 2)}\n`, "utf8");
console.log(JSON.stringify({ output, status: result.status, browsers: browsers.map((item) => item.browser), gates: result.gates }));
if (result.status !== "PASSED" || Object.values(result.gates).some((gate) => !gate)) process.exitCode = 1;
