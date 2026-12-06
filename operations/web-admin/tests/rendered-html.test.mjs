import assert from "node:assert/strict";
import test from "node:test";

async function render(path = "/") {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);

  return worker.fetch(
    new Request(`http://localhost${path}`, {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("server-renders the Falconest operations console", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>Falconest Doc Ops<\/title>/i);
  assert.match(html, /FALCONEST/);
  assert.match(html, /文档转换/);
  assert.match(html, /运行总览/);
  assert.match(html, /工具评测/);
  assert.doesNotMatch(html, /codex-preview|Your site is taking shape/i);
  assert.doesNotMatch(html, /react-loading-skeleton/i);
});

test("server-renders the standalone artifact viewer route", async () => {
  const response = await render(
    "/viewer?job=test-run&source=1&kind=pdf",
  );
  assert.equal(response.status, 200);
  const html = await response.text();
  assert.match(html, /Falconest Doc Ops/);
  assert.match(html, /FALCONEST DOC OPS|正在加载查看器/);
});

test("server-renders the in-page job file explorer route", async () => {
  const response = await render("/jobs/test-run");
  assert.equal(response.status, 200);
  const html = await response.text();
  assert.match(html, /正在加载阅览器|JOB FILE EXPLORER/);
});
