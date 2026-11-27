/** 状态/信号 → Naive UI NTag type 映射（语义与旧版控制台一致）。 */

export type TagType = "default" | "primary" | "info" | "success" | "warning" | "error";

const MAP: Record<string, TagType> = {
  // case 状态
  closed: "success",
  triaged: "info",
  blocked: "error",
  closed_rejected: "warning",
  in_progress: "warning",
  created: "default",
  // 通用执行状态
  done: "success",
  running: "warning",
  timeout: "error",
  failed: "error",
  pending: "default",
  // 信号
  error: "error",
  warn: "warning",
  info: "info",
  none: "default",
  // 计划来源
  workflow: "info",
  llm: "warning",
  // 其他
  ok: "success",
  ready: "success",
  starting: "warning",
};

export function tagType(v: string | null | undefined): TagType {
  if (!v) return "default";
  return MAP[v] ?? "default";
}

/** trace 行「关键输出」摘要：与旧模板 case.html 的取字段逻辑一致。 */
export function outputSummary(row: {
  output?: Record<string, unknown> | null;
  error?: { code?: string; detail?: string } | null;
}): string {
  const parts: string[] = [];
  const o = row.output;
  if (o) {
    if (o.rca !== undefined) parts.push(`rca=${o.rca}`);
    if (o.reproducible !== undefined) parts.push(`repro=${o.reproducible}`);
    if (o.verdict !== undefined) parts.push(`verdict=${o.verdict}(${o.reason_code ?? "-"})`);
    if (o.ticket_status !== undefined)
      parts.push(`ticket=${o.ticket_status} ${o.external_key ?? ""}`.trim());
    if (o.counts !== undefined) parts.push(`counts=${JSON.stringify(o.counts)}`);
  } else if (row.error) {
    return `${row.error.code}: ${(row.error.detail ?? "").slice(0, 120)}`;
  }
  return parts.join(" · ");
}

const pad = (n: number) => String(n).padStart(2, "0");

export function fmtTime(iso: string | null | undefined, style: "full" | "md" | "hms" = "full"): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const y = d.getFullYear();
  const mo = pad(d.getMonth() + 1);
  const da = pad(d.getDate());
  const hh = pad(d.getHours());
  const mi = pad(d.getMinutes());
  const ss = pad(d.getSeconds());
  if (style === "hms") return `${hh}:${mi}:${ss}`;
  if (style === "md") return `${mo}-${da} ${hh}:${mi}:${ss}`;
  return `${y}-${mo}-${da} ${hh}:${mi}:${ss}`;
}
