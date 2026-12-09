/** 状态/信号 → 视觉语义档位（规范 §2.1 状态点四色 + 语义色）。
 *  返回档位名，由 StatusTag / IconTile 决定具体色值。 */
import { t } from "../i18n";

export type Tone = "neutral" | "muted" | "success" | "warning" | "danger" | "running";

const TONE_MAP: Record<string, Tone> = {
  // 任务状态
  closed: "success",
  closed_rejected: "warning",
  triaged: "running",
  in_progress: "running",
  blocked: "danger",
  created: "muted",
  // 通用执行状态
  done: "success",
  ok: "success",
  ready: "success",
  passed: "success",
  verified: "success",
  running: "running",
  starting: "running",
  // 大屏快照的 agent 状态灯（bigscreen_hub.OUTCOME_TO_NODE）
  processing: "running",
  idle: "muted",
  pending: "muted",
  waiting: "muted",
  // 评审暂停：任务停在断点上等人工裁决（review_pauses.status=waiting 的任务级状态）
  waiting_review: "warning",
  timeout: "danger",
  failed: "danger",
  error: "danger",
  blocked_reason: "danger",
  skipped: "muted",
  degraded: "warning",
  // 信号
  info: "muted",
  warn: "warning",
  none: "muted",
};

export function statusTone(v: string | null | undefined): Tone {
  if (!v) return "muted";
  return TONE_MAP[v] ?? "neutral";
}

/** trace 行「关键输出」摘要：与旧模板详情页的取字段逻辑一致。 */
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

export function fmtTime(
  iso: string | null | undefined,
  style: "full" | "md" | "hms" = "full",
): string {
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

/** 相对时间（侧栏会话行、列表时间列；§3.2 时间列 12 灰 tabular-nums）。 */
export function relTime(iso: string | null | undefined): string {
  if (!iso) return t("common.na");
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return String(iso);
  const diff = Math.max(0, Date.now() - ts);
  const m = Math.floor(diff / 60000);
  if (m < 1) return t("common.justNow");
  if (m < 60) return `${m}min`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h`;
  const d = Math.floor(h / 24);
  if (d < 8) return `${d}d`;
  return fmtTime(iso, "md").slice(0, 5);
}

export function fmtNum(n: number | null | undefined): string {
  if (n === null || n === undefined || Number.isNaN(n)) return t("common.na");
  return n.toLocaleString("en-US");
}

/** 计划步骤链摘要：`stage·mode` 用 `›` 串联（紧凑写法）。 */
export function stepChainSummary(
  steps: { stage: string; mode?: string | null }[] | undefined,
): string {
  if (!steps || !steps.length) return "-";
  return steps.map((s) => (s.mode ? `${s.stage}·${s.mode}` : s.stage)).join(" › ");
}

/** 把 unknown 安全转成一行文本（表格/键值行用）。 */
export function textOf(v: unknown, max = 160): string {
  if (v === null || v === undefined) return "-";
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s.length > max ? `${s.slice(0, max)}…` : s;
}
