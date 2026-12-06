import type { ReactNode } from "react";

export function ReportLink({ href, children = "查看报告" }: { href?: string; children?: ReactNode }) {
  if (!href) return <span className="muted">暂无</span>;
  return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
}
