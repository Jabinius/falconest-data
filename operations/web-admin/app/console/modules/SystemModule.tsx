"use client";
import { ReportLink } from "../components/ReportLink";
import { StatusBadge } from "../components/StatusBadge";
import type { ConsoleSummary } from "../types";

function bytes(value: number) { if (!value) return "0 B"; const units = ["B", "KiB", "MiB", "GiB", "TiB"]; const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1); return `${(value / 1024 ** index).toFixed(index > 2 ? 1 : 0)} ${units[index]}`; }

export function SystemModule({ summary }: { summary: ConsoleSummary }) {
  const system = summary.system;
  return <div className="module-stack"><div className="module-toolbar"><div><p className="eyebrow">SYSTEM</p><h1>系统状态</h1><p className="hero-note">Worker、连接、资源和版本</p></div><StatusBadge status={system.api.status} /></div><div className="metric-grid"><div className="metric-card"><span>Worker 在线</span><strong>{system.workers.filter((worker) => worker.online).length}</strong><small>共 {system.workers.length} 个</small></div><div className="metric-card"><span>GPU</span><strong>{system.gpu.available ? "在线" : "—"}</strong><small>{system.gpu.name ?? "未发现本地 GPU"}</small></div><div className="metric-card"><span>连接</span><strong>{[system.connections.mysql && "MySQL", system.connections.oss && "OSS"].filter(Boolean).join(" / ") || "本地"}</strong><small>协议 {system.api.protocol}</small></div><div className="metric-card"><span>磁盘剩余</span><strong>{bytes(system.disk.free_bytes)}</strong><small>已用 {bytes(system.disk.used_bytes)}</small></div></div><div className="evaluation-grid"><section className="panel"><div className="panel-heading"><div><p className="eyebrow">WORKERS</p><h2>Worker 心跳</h2></div><ReportLink href="/admin-api/docs/system">查看说明</ReportLink></div><div className="compact-list">{system.workers.map((worker) => <div className="compact-list-row" key={worker.worker_id}><div><strong>{worker.worker_id}</strong><small>{worker.worker_version ?? "—"}{worker.current_job_id ? ` · ${worker.current_job_id}` : ""}</small></div><StatusBadge status={worker.online ? "PASS" : "WARN"} /></div>)}</div></section><section className="panel"><div className="panel-heading"><div><p className="eyebrow">UPGRADE</p><h2>版本升级</h2></div></div><div className="empty-state">{system.upgrade.available ? "发现候选版本" : "当前无候选升级"}<p><small>自动提升：关闭</small></p><ReportLink href="/admin-api/docs/system">查看升级报告</ReportLink></div></section></div></div>;
}

