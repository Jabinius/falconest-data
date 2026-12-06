"use client";

import { useCallback, useEffect, useState } from "react";
import { FalconestLogo } from "./components/falconest-logo";
import { api } from "./console/api";
import { EvaluationModule } from "./console/modules/EvaluationModule";
import { RunModule } from "./console/modules/RunModule";
import { SystemModule } from "./console/modules/SystemModule";
import { ToolsModule } from "./console/modules/ToolsModule";
import type { ConsoleSummary, Job, Profile, View } from "./console/types";

const navItems: Array<{ id: View; label: string; mark: string }> = [
  { id: "run", label: "运行", mark: "01" },
  { id: "tools", label: "工具", mark: "02" },
  { id: "evaluation", label: "评测", mark: "03" },
  { id: "system", label: "系统", mark: "04" },
];

export default function Home() {
  const [view, setView] = useState<View>("run");
  const [summary, setSummary] = useState<ConsoleSummary | null>(null);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [showNewJob, setShowNewJob] = useState(false);
  const [connected, setConnected] = useState(false);
  const [lastError, setLastError] = useState("");
  const [toast, setToast] = useState("");
  const [mobileNav, setMobileNav] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const data = await api<ConsoleSummary>("/api/v1/console/summary");
      setSummary(data);
      setConnected(true);
      setLastError("");
    } catch (error) {
      setConnected(false);
      setLastError(error instanceof Error ? error.message : "管理 API 不可用");
    }
  }, []);

  const loadJobs = useCallback(async () => {
    try {
      const data = await api<{ items: Job[] }>("/api/v1/jobs");
      setJobs(data.items);
      setConnected(true);
    } catch (error) {
      setLastError(error instanceof Error ? error.message : "任务接口不可用");
    }
  }, []);

  const loadProfiles = useCallback(async () => {
    try {
      const data = await api<{ items: Profile[] }>("/api/document-processing/profiles");
      setProfiles(data.items ?? []);
    } catch (error) {
      setLastError(error instanceof Error ? error.message : "工具 profile 不可用");
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void loadSummary(); void loadProfiles(); }, 0);
    const refresh = window.setInterval(() => { void loadSummary(); }, 10000);
    return () => { window.clearTimeout(timer); window.clearInterval(refresh); };
  }, [loadSummary, loadProfiles]);

  function notify(message: string) {
    setToast(message);
    window.setTimeout(() => setToast(""), 3200);
  }

  function openNewJob() {
    if (!profiles.length) void loadProfiles();
    setShowNewJob(true);
  }

  function renderModule() {
    if (!summary) return <div className="empty-state">正在连接本地管理 API…</div>;
    if (view === "tools") return <ToolsModule summary={summary} />;
    if (view === "evaluation") return <EvaluationModule summary={summary} />;
    if (view === "system") return <SystemModule summary={summary} />;
    return <RunModule summary={summary} jobs={jobs} onNewJob={openNewJob} onRefresh={loadSummary} onLoadJobs={loadJobs} />;
  }

  return <div className="app-shell">
    <aside className={`sidebar ${mobileNav ? "mobile-open" : ""}`}>
      <div className="brand"><div className="brand-mark"><FalconestLogo aria-hidden="true" title="" /></div><div><strong>FALCONEST</strong><span>DOC OPS</span></div></div>
      <nav aria-label="主导航">{navItems.map((item) => <button key={item.id} className={view === item.id ? "active" : ""} onClick={() => { setView(item.id); setMobileNav(false); }}>{item.mark}{item.label}<i>→</i></button>)}</nav>
      <div className="sidebar-foot"><div className="local-state"><i className={connected ? "" : "offline"} /><div><strong>{connected ? "LOCAL API" : "API OFFLINE"}</strong><span>{connected ? "本地数据已连接" : lastError}</span></div></div><p>v0.1 · 本地文档解析</p></div>
    </aside>
    <main><header className="topbar"><button className="mobile-menu" onClick={() => setMobileNav((value) => !value)} aria-label="打开导航">☰</button><div className="breadcrumb"><span>FALCONEST /</span><strong>{navItems.find((item) => item.id === view)?.label}</strong></div><div className="topbar-right"><span className={`top-status ${connected ? "" : "offline"}`}><i />{connected ? "管理 API 已连接" : "保留最后成功数据"}</span><button className="icon-button" onClick={() => void loadSummary()} aria-label="刷新">↻</button><div className="avatar">JB</div></div></header>{lastError ? <div className="api-warning">管理 API 暂不可用：{lastError}</div> : null}<div className="content">{renderModule()}</div></main>
    {showNewJob ? <NewJobModal profiles={profiles} onClose={() => setShowNewJob(false)} onCreated={async () => { setShowNewJob(false); await Promise.all([loadSummary(), loadJobs()]); setView("run"); notify("任务已提交到本地队列"); }} /> : null}
    {toast ? <div className="toast">{toast}</div> : null}
  </div>;
}

function NewJobModal({ profiles, onClose, onCreated }: { profiles: Profile[]; onClose: () => void; onCreated: () => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [profileId, setProfileId] = useState(profiles.find((item) => item.recommended)?.profile_id ?? profiles[0]?.profile_id ?? "");
  const [source, setSource] = useState("local");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selected = profiles.find((item) => item.profile_id === profileId);

  useEffect(() => {
    if (!profileId && profiles.length) {
      setProfileId(profiles.find((item) => item.recommended)?.profile_id ?? profiles[0].profile_id);
    }
  }, [profileId, profiles]);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onClose();
    };
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [busy, onClose]);

  async function submit() {
    if (!file) { setError("请选择 PDF 或图片文件"); return; }
    if (!profileId) { setError("没有可用的本地 profile"); return; }
    setBusy(true); setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("profile_id", profileId);
      body.append("framework", selected?.framework ?? "mineru");
      body.append("version", selected?.framework_version ?? "");
      body.append("mode", selected?.mode ?? "hybrid-high");
      body.append("source", source);
      await api("/api/document-processing/jobs", { method: "POST", body });
      await onCreated();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "提交失败");
    } finally { setBusy(false); }
  }

  return <div className="modal-backdrop" onClick={onClose}><div className="modal-card" onClick={(event) => event.stopPropagation()}><div className="panel-heading"><div><p className="eyebrow">NEW RUN</p><h2>新建转换</h2></div><button className="text-button" onClick={onClose}>关闭</button></div><div className="modal-body"><label className="file-drop"><span>选择文档</span><input type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />{file ? <strong>{file.name}</strong> : <small>PDF / PNG / JPG / TIFF</small>}</label><label><span>本地工具 profile</span><select value={profileId} onChange={(event) => setProfileId(event.target.value)}>{profiles.map((profile) => <option key={profile.profile_id} value={profile.profile_id}>{profile.profile_id}{profile.recommended ? " · 推荐" : ""}</option>)}</select></label><label><span>任务范围</span><select value={source} onChange={(event) => setSource(event.target.value)}><option value="local">本机直接转换</option><option value="distributed">OSS + MySQL 分布式任务</option></select></label><div className="offline-notice"><span>OFFLINE</span> 默认禁用远端 OCR/VLM 服务。</div>{error ? <p className="form-error">{error}</p> : null}<div className="modal-actions"><button className="button ghost" onClick={onClose}>取消</button><button className="button primary" onClick={() => void submit()} disabled={busy}>{busy ? "提交中…" : "提交任务"}</button></div></div></div></div>;
}
