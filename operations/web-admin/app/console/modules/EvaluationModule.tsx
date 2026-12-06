"use client";

import { EmptyState } from "../components/EmptyState";
import { ReportLink } from "../components/ReportLink";
import { StatusBadge } from "../components/StatusBadge";
import type { ConsoleSummary } from "../types";

export function EvaluationModule({ summary }: { summary: ConsoleSummary }) {
  const evaluation = summary.evaluation;
  return (
    <div className="module-stack">
      <div className="module-toolbar">
        <div>
          <p className="eyebrow">EVALUATION</p>
          <h1>正式评测</h1>
          <p className="hero-note">OmniDocBench 官方 end-to-end evaluator</p>
        </div>
        <StatusBadge status={evaluation.status} />
      </div>

      <div className="evaluation-grid">
        <section className="panel">
          <div className="panel-heading">
            <div><p className="eyebrow">REFERENCE SETS</p><h2>官方标注</h2></div>
            <ReportLink href="/admin-api/docs/evaluation">查看说明</ReportLink>
          </div>
          <div className="compact-list">
            {evaluation.official_sets.map((set) => (
              <div className="compact-list-row" key={set.id}>
                <div><strong>{set.split}</strong><small>{set.page_count} 页 · {set.annotation_path}</small></div>
                <StatusBadge status={set.formal_comparison_allowed ? "PASS" : "WARN"} />
              </div>
            ))}
          </div>
        </section>
        <section className="panel">
          <div className="panel-heading"><div><p className="eyebrow">GATES</p><h2>评测门禁</h2></div></div>
          <div className="compact-list">
            {evaluation.gates.map((gate) => (
              <div className="compact-list-row" key={gate.id}><span>{gate.id}</span><StatusBadge status={gate.status} /></div>
            ))}
          </div>
        </section>
      </div>

      <section className="table-wrap">
        <table className="data-table">
          <thead><tr><th>对象</th><th>组别</th><th>文本 Edit_dist</th><th>公式 CDM</th><th>表格 TEDS</th><th>阅读顺序</th><th>证据</th></tr></thead>
          <tbody>
            {evaluation.results.length ? evaluation.results.map((row) => (
              <tr key={row.id}>
                <td><strong>{row.candidate}</strong><small className="table-secondary">{row.split} · {row.page_count} 页</small></td>
                <td><StatusBadge status={row.lineage === "public_tool" ? "PASS" : "RUNNING"} /><small className="table-secondary">{row.lineage === "public_tool" ? "公开工具" : "本地流水线"}</small></td>
                <td>{row.metrics.text_edit_dist?.toFixed(4) ?? "—"}</td>
                <td>{row.metrics.formula_cdm?.toFixed(2) ?? "—"}</td>
                <td>{row.metrics.table_teds?.toFixed(2) ?? "—"}</td>
                <td>{row.metrics.reading_order_edit_dist?.toFixed(4) ?? "—"}</td>
                <td><ReportLink href={`/admin-api/api/v1/console/reports/${encodeURIComponent(row.id)}`}>报告</ReportLink></td>
              </tr>
            )) : <tr><td colSpan={7}><EmptyState>暂无正式 scorecard</EmptyState></td></tr>}
          </tbody>
        </table>
      </section>

      <div className="notice-panel"><strong>线性代数教材：探索性参考</strong><span>source-derived reference，不可用于正式排名或官方结论。</span><ReportLink href="/admin-api/docs/evaluation">边界说明</ReportLink></div>
    </div>
  );
}

