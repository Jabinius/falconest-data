"use client";

import DOMPurify from "dompurify";
import renderMathInElement from "katex/contrib/auto-render";
import "katex/dist/katex.min.css";
import { marked } from "marked";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import "./viewer.css";
import { FalconestLogo } from "../components/falconest-logo";

const API_URL =
  process.env.NEXT_PUBLIC_ADMIN_API_URL ?? "/admin-api";

type ViewerKind =
  | "pdf"
  | "markdown"
  | "html"
  | "json"
  | "image"
  | "text"
  | "binary";

function encodeArtifactPath(path: string) {
  return path
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
}

function ViewerContent() {
  const params = useSearchParams();
  const jobId = params.get("job") ?? "";
  const path = params.get("path") ?? "";
  const source = params.get("source") === "1";
  const kind = (params.get("kind") ?? "binary") as ViewerKind;
  const [text, setText] = useState("");
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(
    ["markdown", "json", "text"].includes(kind),
  );
  const markdownRef = useRef<HTMLDivElement>(null);

  const contentUrl = useMemo(() => {
    if (!jobId) return "";
    if (source) return `${API_URL}/api/v1/jobs/${encodeURIComponent(jobId)}/source`;
    return `${API_URL}/api/v1/artifacts/${encodeURIComponent(jobId)}/${encodeArtifactPath(path)}`;
  }, [jobId, path, source]);

  const title = source ? "原文件" : path.split("/").pop() || "文件查看";

  useEffect(() => {
    document.title = `${title} · Falconest Viewer`;
  }, [title]);

  useEffect(() => {
    if (!contentUrl || !["markdown", "json", "text"].includes(kind)) return;
    let cancelled = false;
    fetch(contentUrl)
      .then(async (response) => {
        if (!response.ok) throw new Error(`文件读取失败：${response.status}`);
        return response.text();
      })
      .then(async (value) => {
        if (cancelled) return;
        if (kind === "json") {
          try {
            setText(JSON.stringify(JSON.parse(value), null, 2));
          } catch {
            setText(value);
          }
        } else if (kind === "markdown") {
          const rendered = await marked.parse(value, {
            gfm: true,
            breaks: false,
          });
          setHtml(
            DOMPurify.sanitize(rendered, {
              USE_PROFILES: { html: true },
              FORBID_TAGS: ["script", "iframe", "object", "embed"],
              FORBID_ATTR: ["style", "onerror", "onclick", "onload"],
            }),
          );
        } else {
          setText(value);
        }
      })
      .catch((caught) => {
        if (!cancelled) {
          setError(caught instanceof Error ? caught.message : "文件读取失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [contentUrl, kind]);

  useEffect(() => {
    if (kind !== "markdown" || !markdownRef.current || !html) return;
    const container = markdownRef.current;
    const baseDirectory = path.includes("/")
      ? path.slice(0, path.lastIndexOf("/") + 1)
      : "";
    const resolveLocal = (value: string) => {
      if (
        !value ||
        value.startsWith("#") ||
        /^(https?:|mailto:|data:|blob:)/i.test(value)
      ) {
        return value;
      }
      const normalized = new URL(value, `http://viewer/${baseDirectory}`)
        .pathname.slice(1);
      return `${API_URL}/api/v1/artifacts/${encodeURIComponent(jobId)}/${encodeArtifactPath(normalized)}`;
    };
    container.querySelectorAll<HTMLImageElement>("img[src]").forEach((image) => {
      image.src = resolveLocal(image.getAttribute("src") ?? "");
      image.loading = "lazy";
    });
    container.querySelectorAll<HTMLAnchorElement>("a[href]").forEach((anchor) => {
      anchor.href = resolveLocal(anchor.getAttribute("href") ?? "");
      anchor.target = "_blank";
      anchor.rel = "noreferrer";
    });
    renderMathInElement(container, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "\\[", right: "\\]", display: true },
        { left: "\\(", right: "\\)", display: false },
        { left: "$", right: "$", display: false },
      ],
      throwOnError: false,
      strict: false,
    });
  }, [html, jobId, kind, path]);

  if (!jobId || (!source && !path)) {
    return <div className="viewer-error">缺少任务 ID 或文件路径。</div>;
  }

  return (
    <div className="viewer-shell">
      <header className="viewer-toolbar">
        <div>
          <Link href="/" className="viewer-brand">
            <FalconestLogo aria-hidden="true" title="" />
            <span>FALCONEST DOC OPS</span>
          </Link>
          <span>/</span>
          <strong>{title}</strong>
        </div>
        <div className="viewer-toolbar-actions">
          <span>{kind.toUpperCase()}</span>
          <a href={contentUrl} target="_blank" rel="noreferrer">
            打开原始响应
          </a>
          <a href={contentUrl} download>
            下载
          </a>
        </div>
      </header>
      <main className={`viewer-stage viewer-${kind}`}>
        {error && <div className="viewer-error">{error}</div>}
        {loading && <div className="viewer-loading">正在渲染文件…</div>}
        {!error && kind === "pdf" && (
          <object className="pdf-viewer" data={contentUrl} type="application/pdf">
            <iframe title={title} src={contentUrl} />
            <p>
              当前浏览器不能内嵌 PDF。
              <a href={contentUrl}>点击打开原文件</a>
            </p>
          </object>
        )}
        {!error && kind === "html" && (
          <iframe
            className="html-viewer"
            title={title}
            src={contentUrl}
            sandbox="allow-scripts allow-same-origin"
          />
        )}
        {!error && kind === "image" && (
          <div className="image-viewer">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={contentUrl} alt={title} />
          </div>
        )}
        {!error && kind === "markdown" && (
          <article
            ref={markdownRef}
            className="markdown-viewer"
            dangerouslySetInnerHTML={{ __html: html }}
          />
        )}
        {!error && ["json", "text"].includes(kind) && (
          <pre className={`code-viewer code-${kind}`}>{text}</pre>
        )}
        {!error && kind === "binary" && (
          <div className="viewer-empty">
            <strong>该文件不支持浏览器内预览</strong>
            <p>可以下载后使用本地应用打开。</p>
            <a href={contentUrl} download>
              下载文件
            </a>
          </div>
        )}
      </main>
    </div>
  );
}

export default function ViewerPage() {
  return (
    <Suspense fallback={<div className="viewer-loading">正在加载查看器…</div>}>
      <ViewerContent />
    </Suspense>
  );
}
