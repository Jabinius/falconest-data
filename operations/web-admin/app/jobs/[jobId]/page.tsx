"use client";

import DOMPurify from "dompurify";
import renderMathInElement from "katex/contrib/auto-render";
import "katex/dist/katex.min.css";
import { marked } from "marked";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import "./explorer.css";

const API_URL =
  process.env.NEXT_PUBLIC_ADMIN_API_URL ?? "/admin-api";

type ArtifactKind =
  | "pdf"
  | "markdown"
  | "html"
  | "json"
  | "image"
  | "text"
  | "binary";

type ArtifactCategory =
  | "source"
  | "intermediate"
  | "final"
  | "validation"
  | "support";

type ArtifactItem = {
  name: string;
  path: string;
  category: ArtifactCategory;
  kind: ArtifactKind;
  mime_type: string;
  size_bytes: number;
  content_url: string;
};

type ArtifactCompatibility = {
  mode: "strict" | "legacy-read-only" | string;
  source_protocol_version: string;
  schema_valid?: boolean;
  warnings?: string[];
};

type Job = {
  id: string;
  source: string;
  file_name: string;
  framework: string;
  framework_version?: string;
  mode: string;
  status: string;
  progress_stage?: string;
  progress_percent?: number;
  page_total?: number;
  page_done?: number;
  elapsed_seconds?: number;
  error_message?: string;
};

const groups: Array<{
  id: ArtifactCategory;
  title: string;
  description: string;
}> = [
  { id: "source", title: "原文件", description: "提交时的 PDF 或图片" },
  {
    id: "intermediate",
    title: "转换中间结果",
    description: "原始识别、布局、模型数据与日志",
  },
  {
    id: "final",
    title: "最终结果",
    description: "统一 JSON、Markdown 与 HTML",
  },
  {
    id: "validation",
    title: "验证结果",
    description: "质量报告与公式检查",
  },
  {
    id: "support",
    title: "支持资源",
    description: "离线字体与渲染资源",
  },
];

function formatBytes(value = 0) {
  if (!value) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  const index = Math.min(
    Math.floor(Math.log(value) / Math.log(1024)),
    units.length - 1,
  );
  return `${(value / 1024 ** index).toFixed(index > 2 ? 1 : 0)} ${units[index]}`;
}

function formatDuration(value?: number) {
  if (value === undefined || value === null) return "—";
  if (value < 60) return `${value.toFixed(1)} 秒`;
  return `${Math.floor(value / 60)} 分 ${Math.round(value % 60)} 秒`;
}

function encodeArtifactPath(path: string) {
  return path
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
}

function apiHeaders(): Record<string, string> {
  const token =
    typeof window === "undefined"
      ? ""
      : window.sessionStorage.getItem("falconest-admin-token") ?? "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function artifactContentUrl(jobId: string, artifact: ArtifactItem) {
  if (artifact.content_url) {
    if (/^https?:\/\//i.test(artifact.content_url)) {
      return artifact.content_url;
    }
    const normalized = artifact.content_url.startsWith("/")
      ? artifact.content_url
      : `/${artifact.content_url}`;
    return `${API_URL}${normalized}`;
  }
  if (artifact.category === "source") {
    return `${API_URL}/api/v1/jobs/${encodeURIComponent(jobId)}/source`;
  }
  return `${API_URL}/api/v1/artifacts/${encodeURIComponent(jobId)}/${encodeArtifactPath(artifact.path)}`;
}

function FilePreview({
  jobId,
  artifact,
}: {
  jobId: string;
  artifact: ArtifactItem | null;
}) {
  const [text, setText] = useState("");
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(
    Boolean(artifact && ["markdown", "json", "text"].includes(artifact.kind)),
  );
  const markdownRef = useRef<HTMLElement>(null);

  const contentUrl = useMemo(
    () => (artifact ? artifactContentUrl(jobId, artifact) : ""),
    [artifact, jobId],
  );

  useEffect(() => {
    if (
      !artifact ||
      !["markdown", "json", "text"].includes(artifact.kind)
    ) {
      return;
    }
    let cancelled = false;
    fetch(contentUrl, { headers: apiHeaders() })
      .then(async (response) => {
        if (!response.ok) throw new Error(`文件读取失败：${response.status}`);
        return response.text();
      })
      .then(async (value) => {
        if (cancelled) return;
        if (artifact.kind === "json") {
          try {
            setText(JSON.stringify(JSON.parse(value), null, 2));
          } catch {
            setText(value);
          }
          return;
        }
        if (artifact.kind === "markdown") {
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
          return;
        }
        setText(value);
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
  }, [artifact, contentUrl]);

  useEffect(() => {
    if (artifact?.kind !== "markdown" || !markdownRef.current || !html) return;
    const container = markdownRef.current;
    const baseDirectory = artifact.path.includes("/")
      ? artifact.path.slice(0, artifact.path.lastIndexOf("/") + 1)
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
  }, [artifact, html, jobId]);

  if (!artifact) {
    return (
      <div className="explorer-empty">
        <strong>选择一个文件开始阅览</strong>
        <p>原文件、中间结果和最终结果都可以在这里直接预览。</p>
      </div>
    );
  }

  return (
    <section className="preview-pane">
      <header className="preview-toolbar">
        <div className="preview-title">
          <span className={`file-kind kind-${artifact.kind}`}>
            {artifact.kind}
          </span>
          <div>
            <strong>{artifact.name}</strong>
            <small>{artifact.path}</small>
          </div>
        </div>
        <div className="preview-actions">
          <span>{formatBytes(artifact.size_bytes)}</span>
          <a href={contentUrl} download>
            下载
          </a>
        </div>
      </header>
      <div className={`preview-stage preview-${artifact.kind}`}>
        {error && <div className="preview-error">{error}</div>}
        {loading && <div className="preview-loading">正在渲染文件…</div>}
        {!error && artifact.kind === "pdf" && (
          <object
            className="embedded-pdf"
            data={contentUrl}
            type="application/pdf"
          >
            <iframe title={artifact.name} src={contentUrl} />
            <p>
              当前浏览器不能内嵌 PDF。
              <a href={contentUrl}>点击查看原文件</a>
            </p>
          </object>
        )}
        {!error && artifact.kind === "html" && (
          <iframe
            className="embedded-html"
            title={artifact.name}
            src={contentUrl}
            sandbox="allow-scripts allow-same-origin"
          />
        )}
        {!error && artifact.kind === "image" && (
          <div className="embedded-image">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={contentUrl} alt={artifact.name} />
          </div>
        )}
        {!error && artifact.kind === "markdown" && (
          <article
            ref={markdownRef}
            className="embedded-markdown"
            dangerouslySetInnerHTML={{ __html: html }}
          />
        )}
        {!error && ["json", "text"].includes(artifact.kind) && (
          <pre className={`embedded-code code-${artifact.kind}`}>{text}</pre>
        )}
        {!error && artifact.kind === "binary" && (
          <div className="explorer-empty">
            <strong>该文件不能在浏览器内预览</strong>
            <p>可以下载后使用本地应用打开。</p>
          </div>
        )}
      </div>
    </section>
  );
}

function JobExplorer() {
  const params = useParams<{ jobId: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const jobId = Array.isArray(params.jobId) ? params.jobId[0] : params.jobId;
  const [job, setJob] = useState<Job | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactItem[]>([]);
  const [query, setQuery] = useState("");
  const [compatibility, setCompatibility] =
    useState<ArtifactCompatibility | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const selectedPath = searchParams.get("path");
  const selectedSource = searchParams.get("source") === "1";

  const selectedArtifact = useMemo(() => {
    if (selectedSource) {
      return artifacts.find((item) => item.category === "source") ?? null;
    }
    if (selectedPath) {
      return artifacts.find((item) => item.path === selectedPath) ?? null;
    }
    return (
      artifacts.find(
        (item) => item.category === "final" && item.kind === "html",
      ) ??
      artifacts.find(
        (item) => item.category === "final" && item.kind === "markdown",
      ) ??
      artifacts.find((item) => item.category === "source") ??
      artifacts[0] ??
      null
    );
  }, [artifacts, selectedPath, selectedSource]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const headers = apiHeaders();
      const jobRequest = fetch(
        `${API_URL}/api/v1/jobs/${encodeURIComponent(jobId)}`,
        { headers },
      );
      const collected: ArtifactItem[] = [];
      let offset = 0;
      let truncated = true;
      let inventoryError = "";
      let inventoryCompatibility: ArtifactCompatibility | null = null;
      while (truncated) {
        const response = await fetch(
          `${API_URL}/api/v1/jobs/${encodeURIComponent(jobId)}/artifacts?limit=1000&offset=${offset}`,
          { headers },
        );
        if (!response.ok) {
          inventoryError = `文件索引读取失败：${response.status}`;
          break;
        }
        const page = (await response.json()) as {
          items: ArtifactItem[];
          truncated: boolean;
          compatibility?: ArtifactCompatibility | null;
        };
        inventoryCompatibility ??= page.compatibility ?? null;
        collected.push(...page.items);
        offset += page.items.length;
        truncated = page.truncated && page.items.length > 0;
      }
      const jobResponse = await jobRequest;
      if (!jobResponse.ok) {
        throw new Error(`任务读取失败：${jobResponse.status}`);
      }
      setJob((await jobResponse.json()) as Job);
      setArtifacts(collected);
      setCompatibility(inventoryCompatibility);
      if (inventoryError) setError(inventoryError);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "任务读取失败");
    } finally {
      setLoading(false);
    }
  }, [jobId]);

  useEffect(() => {
    const initialLoad = window.setTimeout(() => {
      void loadData();
    }, 0);
    return () => window.clearTimeout(initialLoad);
  }, [loadData]);

  useEffect(() => {
    if (job?.file_name) {
      document.title = `${job.file_name} · Falconest 文件阅览器`;
    }
  }, [job?.file_name]);

  const selectArtifact = (artifact: ArtifactItem) => {
    const target = new URLSearchParams();
    if (artifact.category === "source") {
      target.set("source", "1");
    } else {
      target.set("path", artifact.path);
    }
    router.replace(`/jobs/${encodeURIComponent(jobId)}?${target.toString()}`);
  };

  const visibleArtifacts = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return artifacts;
    return artifacts.filter((artifact) =>
      `${artifact.name} ${artifact.path} ${artifact.kind}`
        .toLowerCase()
        .includes(normalized),
    );
  }, [artifacts, query]);

  return (
    <div className="explorer-shell">
      <header className="explorer-header">
        <div className="explorer-heading">
          <button onClick={() => router.back()} aria-label="返回任务列表">
            ←
          </button>
          <div>
            <span>JOB FILE EXPLORER</span>
            <strong>{job?.file_name ?? "正在读取任务…"}</strong>
          </div>
        </div>
        <div className="job-summary">
          <span className={`job-state state-${job?.status.toLowerCase()}`}>
            {job?.status ?? "LOADING"}
          </span>
          <span>
            {job?.framework} {job?.framework_version} · {job?.mode}
          </span>
          <span>
            {job?.page_done ?? 0}/{job?.page_total ?? "—"} 页
          </span>
          <span>{formatDuration(job?.elapsed_seconds)}</span>
          <button onClick={loadData}>刷新</button>
        </div>
      </header>

      {error && <div className="explorer-alert">{error}</div>}
      {compatibility?.mode === "legacy-read-only" && (
        <div className="explorer-legacy">
          <strong>历史协议只读模式</strong>
          <span>
            此任务使用输出协议 {compatibility.source_protocol_version}，
            当前仅提供兼容预览、复制与下载，不视为通过严格 3.0.1 Schema
            校验。
          </span>
        </div>
      )}

      <main className="explorer-workbench">
        <aside className="file-sidebar">
          <div className="task-meta">
            <span>任务 ID</span>
            <code>{jobId}</code>
            <div className="task-progress">
              <i style={{ width: `${job?.progress_percent ?? 0}%` }} />
            </div>
            <small>
              {job?.progress_stage ?? job?.status ?? "加载中"} ·{" "}
              {Math.round(job?.progress_percent ?? 0)}%
            </small>
          </div>

          <label className="file-search">
            <span>⌕</span>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索文件名或类型"
            />
          </label>

          <div className="file-tree" aria-label="任务文件列表">
            {loading && <p className="file-message">正在建立文件索引…</p>}
            {!loading &&
              groups.map((group) => {
                const items = visibleArtifacts.filter(
                  (artifact) => artifact.category === group.id,
                );
                if (!items.length) return null;
                return (
                  <details
                    className="file-group"
                    key={group.id}
                    open={group.id !== "support"}
                  >
                    <summary>
                      <div>
                        <strong>{group.title}</strong>
                        <small>{group.description}</small>
                      </div>
                      <span>{items.length}</span>
                    </summary>
                    <div>
                      {items.map((artifact) => {
                        const active =
                          artifact.category === "source"
                            ? selectedArtifact?.category === "source"
                            : selectedArtifact?.path === artifact.path;
                        return (
                          <button
                            className={`file-entry ${active ? "active" : ""}`}
                            key={`${artifact.category}-${artifact.path}`}
                            onClick={() => selectArtifact(artifact)}
                            title={artifact.path}
                          >
                            <span
                              className={`file-kind kind-${artifact.kind}`}
                            >
                              {artifact.kind}
                            </span>
                            <span>
                              <strong>{artifact.name}</strong>
                              <small>{formatBytes(artifact.size_bytes)}</small>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </details>
                );
              })}
            {!loading && !visibleArtifacts.length && (
              <p className="file-message">没有匹配的文件。</p>
            )}
          </div>
        </aside>

        <FilePreview
          key={
            selectedArtifact
              ? `${selectedArtifact.category}-${selectedArtifact.path}`
              : "empty"
          }
          jobId={jobId}
          artifact={selectedArtifact}
        />
      </main>
    </div>
  );
}

export default function JobExplorerPage() {
  return (
    <Suspense fallback={<div className="explorer-loading">正在加载阅览器…</div>}>
      <JobExplorer />
    </Suspense>
  );
}
