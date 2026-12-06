import type { Status } from "../types";

export function StatusBadge({ status }: { status?: string }) {
  const value = (status || "NOT_AVAILABLE").toUpperCase();
  return <span className={`status status-${value.toLowerCase()}`}><i />{value}</span>;
}

