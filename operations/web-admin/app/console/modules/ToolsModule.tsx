"use client";

import { useMemo, useState } from "react";
import { EmptyState } from "../components/EmptyState";
import { ReportLink } from "../components/ReportLink";
import { StatusBadge } from "../components/StatusBadge";
import type { ConsoleSummary } from "../types";

type Filter = "all" | "stable" | "candidate" | "experimental";

const kindHelp: Record<string, string> = {
  E2E: "完整解析流水线",
  NATIVE: "PDF 原生对象/文字层",
  OCR: "光栅 OCR 组件",
  VLM: "视觉语言模型流水线",
  COMPOSED: "多个解析器组合",
  "VLM-EXPERIMENT": "视觉模型实验候选",
  OTHER: "其他注册工具",
};

export function ToolsModule({ summary }: { summary: ConsoleSummary }) {
  const [filter, setFilter] = useState<Filter>("stable");
  const items = useMemo(() => summary.tools.items.filter((tool) => {
    if (filter === "all") return true;
    if (filter === "stable") return ["stable", "ready", "production"].includes(tool.status);
    if (filter === "candidate") return tool.status.startsWith("candidate");
    return !["stable", "ready", "production"].includes(tool.status) && !tool.status.startsWith("candidate");
  }), [filter, summary.tools.items]);

  return (
    <div className="module-stack">
      <div className="module-toolbar">
        <div>
          <p className="eyebrow">TOOLS</p>
          <h1>工具能力</h1>
          <p className="hero-note">先看方法和模型，再看版本与状态；不同层级工具不混为同一类。</p>
        </div>
        <div className="module-aside">
          {summary.tools.production_count} 个生产工具 · {summary.tools.candidate_count} 个候选工具<br />
          <small>{summary.tools.experimental_count} 个实验工具收起</small>
        </div>
      </div>

      <div className="tool-legend panel">
        <strong>怎么区分</strong>
        {Object.entries(kindHelp).slice(0, 6).map(([kind, text]) => <span key={kind}><b>{kind}</b>{text}</span>)}
      </div>

      <div className="subnav tool-filters">
        {(["stable", "candidate", "experimental", "all"] as Filter[]).map((value) => (
          <button key={value} className={filter === value ? "active" : ""} onClick={() => setFilter(value)}>
            {value === "stable" ? "生产" : value === "candidate" ? "候选" : value === "experimental" ? "实验" : "全部"}
          </button>
        ))}
        <ReportLink href="/admin-api/docs/tools">查看工具说明</ReportLink>
      </div>

      <section className="tool-table panel">
        <div className="panel-heading"><div><p className="eyebrow">COMPARISON</p><h2>方法、模型与边界</h2></div><span className="table-secondary">共 {items.length} 个</span></div>
        {items.length ? <div className="tool-rows">{items.map((tool) => <article className="tool-row" key={tool.id}>
          <div className="tool-identity"><div className={`tool-kind kind-${tool.kind.toLowerCase()}`}>{tool.kind}</div><div><strong>{tool.name}</strong><small>{tool.version ?? "—"} · {tool.mode ?? "default"}</small></div></div>
          <div className="tool-detail"><span className="detail-label">方法</span><strong>{tool.strategy}</strong><small>{tool.best_for}</small></div>
          <div className="tool-detail"><span className="detail-label">模型</span><strong>{tool.model}</strong><small>{tool.model_revision || "版本随工具锁定"}</small></div>
          <div className="tool-detail"><span className="detail-label">限制</span><small>{tool.limitations}</small></div>
          <div className="tool-state"><StatusBadge status={tool.doctor} /><small>{tool.runtime} · {tool.device}</small>{tool.recommended ? <b>推荐</b> : null}</div>
        </article>)}</div> : <EmptyState>当前筛选没有工具</EmptyState>}
      </section>
    </div>
  );
}

