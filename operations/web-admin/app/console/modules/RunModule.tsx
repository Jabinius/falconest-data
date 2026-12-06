"use client";

import { useEffect, useState } from "react";
import { api } from "../api";
import { EmptyState } from "../components/EmptyState";
import { MetricCard } from "../components/MetricCard";
import { ReportLink } from "../components/ReportLink";
import { StatusBadge } from "../components/StatusBadge";
import type { Artifact, ConsoleSummary, Job } from "../types";

function time(value?: string) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function RunModule({ summary, jobs, onNewJob, onRefresh, onLoadJobs }: { summary: ConsoleSummary; jobs: Job[] | null; onNewJob: () => void; onRefresh: () => void; onLoadJobs: () => void }) {
  const [tab, setTab] = useState<"overview" | "jobs">("overview");
  const [selected, setSelected] = useState<Job | null>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!selected) return;
    const previousOverflow = document.body.style.overflow;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelected(null);
    };
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [selected]);

  async function action(id: string, actionName: "cancel" | "retry") {
    setBusy(`${actionName}:${id}`);
    try {
      await api(`/api/v1/jobs/${encodeURIComponent(id)}/${actionName}`, { method: "POST" });
      onRefresh();
      onLoadJobs();
    } finally {
      setBusy(null);
    }
  }

  async function details(job: Job) {
    setSelected(job);
    try {
      const payload = await api<{ items?: Artifact[] }>(`/api/v1/jobs/${encodeURIComponent(job.id)}/artifacts`);
      setArtifacts(payload.items ?? []);
    } catch {
      setArtifacts([]);
    }
  }

  const recent = summary.run.recent_jobs;
  const list = jobs ?? recent;
  return <div className="module-stack">
    <div className="module-toolbar"><div><p className="eyebrow">RUN</p><h1>文档解析运行</h1><p className="hero-note">本地模式 · 任务、队列和结果</p></div><div className="hero-actions"><button className="button primary" onClick={onNewJob}>新建转换 <span>↗</span></button><button className="button ghost" onClick={onRefresh}>刷新</button></div></div>
    <div className="metric-grid">
      <MetricCard label="运行模式" value={summary.run.mode} note={summary.run.runner_alive ? "本地 runner 在线" : "runner 未启动"} />
      <MetricCard label="队列 / 运行" value={`${summary.run.counts.queued} / ${summary.run.counts.running}`} />
      <MetricCard label="成功率" value={`${summary.run.success_rate.toFixed(1)}%`} note={`${summary.run.counts.failed} 个失败`} />
      <MetricCard label="任务总数" value={summary.run.counts.jobs} />
    </div>
    <div className="subnav"><button className={tab === "overview" ? "active" : ""} onClick={() => setTab("overview")}>总览</button><button className={tab === "jobs" ? "active" : ""} onClick={() => { setTab("jobs"); onLoadJobs(); }}>任务列表</button></div>
    {tab === "overview" ? <div className="dashboard-split"><section className="panel"><div className="panel-heading"><div><p className="eyebrow">RECENT</p><h2>最近任务</h2></div><button className="text-button" onClick={() => { setTab("jobs"); onLoadJobs(); }}>查看全部 →</button></div><div className="job-list compact">{recent.length ? recent.map((job) => <JobRow key={job.id} job={job} onOpen={() => details(job)} />) : <EmptyState>还没有转换任务</EmptyState>}</div></section><section className="panel pipeline-panel"><div className="panel-heading"><div><p className="eyebrow">STATUS</p><h2>当前运行</h2></div></div><div className="empty-state">{summary.run.counts.running ? `${summary.run.counts.running} 个任务正在处理` : "当前没有运行中的任务"}<p><button className="button ghost" onClick={() => { setTab("jobs"); onLoadJobs(); }}>打开任务列表</button></p></div></section></div> : <section className="table-wrap"><table className="data-table"><thead><tr><th>文件</th><th>工具</th><th>状态</th><th>进度</th><th>创建时间</th><th>操作</th></tr></thead><tbody>{list.length ? list.map((job) => <tr key={job.id}><td><div className="table-file"><span>PDF</span><div><strong>{job.file_name ?? job.id}</strong><small>{job.id}</small></div></div></td><td>{job.framework ?? "—"}<small className="table-secondary">{job.mode ?? ""}</small></td><td><StatusBadge status={job.status} /></td><td><div className="progress-meta"><span>{job.progress_stage ?? job.status}</span><span>{Math.round(job.progress_percent ?? 0)}%</span></div><div className="progress-track"><i style={{ width: `${Math.min(100, Math.max(0, job.progress_percent ?? 0))}%` }} /></div></td><td>{time(job.created_at)}</td><td><div className="row-actions"><button className="text-button" onClick={() => details(job)}>详情</button>{["RUNNING", "QUEUED"].includes(job.status) ? <button className="text-button" disabled={busy === `cancel:${job.id}`} onClick={() => action(job.id, "cancel")}>取消</button> : null}{["FAILED", "NEEDS_REVIEW"].includes(job.status) ? <button className="text-button" disabled={busy === `retry:${job.id}`} onClick={() => action(job.id, "retry")}>重试</button> : null}</div></td></tr>) : <tr><td colSpan={6}><EmptyState>暂无任务</EmptyState></td></tr>}</tbody></table></section>}
    {selected ? <div className="modal-backdrop" onClick={() => setSelected(null)}><div className="modal-card" onClick={(event) => event.stopPropagation()}><div className="panel-heading"><div><p className="eyebrow">JOB DETAIL</p><h2>{selected.file_name ?? selected.id}</h2></div><button className="text-button" onClick={() => setSelected(null)}>关闭</button></div><div className="modal-body"><p><StatusBadge status={selected.status} /> <span className="table-secondary">{selected.framework} · {selected.mode}</span></p>{selected.error || selected.error_message ? <p className="error-text">{selected.error || selected.error_message}</p> : null}<h3>结果产物</h3>{artifacts.length ? <ul className="artifact-list">{artifacts.map((artifact) => <li key={artifact.path}><span>{artifact.name}</span><ReportLink href={artifact.content_url ?? artifact.viewer_url}>打开</ReportLink></li>)}</ul> : <EmptyState>尚未发现可下载产物</EmptyState>}</div></div></div> : null}
  </div>;
}

function JobRow({ job, onOpen }: { job: Job; onOpen: () => void }) {
  return <button className="job-row job-row-button" onClick={onOpen}><span className="file-mark">PDF</span><span className="job-main"><strong>{job.file_name ?? job.id}</strong><span>{job.framework ?? "—"} · {job.mode ?? ""}</span></span><StatusBadge status={job.status} /><span className="job-time"><small>{time(job.created_at)}</small></span></button>;
}
