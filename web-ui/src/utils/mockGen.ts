/**
 * 模拟输入生成与本机校验（「点我试试」页专用）。
 *
 * 这里的值全部是**本机从契约推出来的**，不是后端返回的样本：
 * 优先级 const → enum[0] → 名字提示 → 类型默认。页面上必须把来源写清楚，
 * 不能把本机造的数据当成真实下发数据（AGENTS.md 规则 13 / 诚实性约束）。
 */

import { t } from "../i18n";

/** 契约字段的最小公共形状（api/types 的 AgentField 与本地样例的 AgentContractField 都满足） */
export interface MockField {
  name: string;
  type: string;
  required: boolean;
  nullable?: boolean;
  source?: string;
  enum?: unknown[];
  const?: unknown;
  items?: Record<string, unknown>;
}

export interface MockIssue {
  field: string;
  message: string;
  level: "error" | "warn";
}

/** 名字 → 像样的模拟值。命中不了就退回类型默认，不硬凑语义。 */
const NAME_HINTS: { re: RegExp; value: (tag: string) => unknown }[] = [
  { re: /^scan_id$/, value: (t) => `scan-${t}` },
  { re: /^task_id$/, value: (t) => `mock-task-${t}` },
  { re: /^run_id$/, value: (t) => `run-${t}` },
  { re: /^step_id$/, value: () => "s1" },
  { re: /^job(_name)?$/, value: () => "os-build-demo" },
  { re: /^jobs_filter$|^jobs$/, value: () => ["os-build-demo"] },
  { re: /^lookback$/, value: () => "24h" },
  { re: /^url$/, value: () => "http://jenkins.local/job/os-build-demo/" },
  { re: /^building$/, value: () => false },
  { re: /^signal$/, value: () => "error" },
  { re: /^source$/, value: () => "mock-jenkins" },
  { re: /^rca$|^reason$/, value: () => "本机模拟：链接阶段缺少符号" }, // i18n-allow 样例载荷内容（发给 agent 的值），不是界面文案
  { re: /^key_frames$/, value: () => ["frame-1"] },
  { re: /^evidence_count$/, value: () => 1 },
  { re: /^confidence$/, value: () => 0.7 },
  { re: /^loop_seq$|^attempt$|^attempts$/, value: () => 1 },
  { re: /^dry_run$/, value: () => false },
  { re: /^repro_attempted$/, value: () => false },
  { re: /^branch$/, value: () => "main" },
  { re: /^commit|^sha/, value: () => "a1b2c3d" },
  { re: /^day$|^date$/, value: () => new Date().toISOString().slice(0, 10) },
  { re: /^note$|^remark$/, value: () => "本机模拟数据" }, // i18n-allow 同上：样例载荷内容
  { re: /^scenario$/, value: () => "default" },
];

function shortTag(): string {
  return Math.random().toString(16).slice(2, 8);
}

function defaultFor(f: MockField, tag: string): unknown {
  if (f.const !== undefined) return f.const;
  if (f.enum && f.enum.length) return f.enum[0];
  if (f.source === "builtin_today") return new Date().toISOString().slice(0, 10);
  for (const h of NAME_HINTS) if (h.re.test(f.name)) return h.value(tag);
  switch (f.type) {
    case "number":
    case "integer":
      return 1;
    case "boolean":
      return true;
    case "array": {
      const item = f.items?.type;
      return [defaultFor({ name: f.name, type: String(item ?? "string"), required: false }, tag)];
    }
    case "object":
      return {};
    case "null":
      return null;
    default:
      // 名字里带 id 的给一个可辨认的假 id，其余给中性占位
      return /id$/i.test(f.name) ? `mock-${f.name}-${tag}` : "mock";
  }
}

/** 按契约字段表造一份模拟输入：默认只填必填 + const/枚举（可展开成全部字段）。 */
export function generateMockInput(fields: MockField[], includeOptional = false): Record<string, unknown> {
  const tag = shortTag();
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    if (!f.required && !includeOptional && f.const === undefined) continue;
    out[f.name] = defaultFor(f, tag);
  }
  return out;
}

/**
 * v3 样例口径：input 是「完整 MQ 报文」两段式 {orchestrator, agent}。
 * 以下三个 helper 让页面既能编辑两段式，也让「试投」永远带着本次信封的 task_id。
 */

/** 两段式形状判定：出现任一区键即视为 wire（agent 区缺失时由 prepareWireInput 兜底补齐） */
export function isWireInputShape(v: Record<string, unknown>): boolean {
  return "agent" in v || "orchestrator" in v;
}

/** 取业务区：wire 取 agent 区，扁平原样返回——本机预校验对业务区做，壳不参与 */
export function businessOf(input: Record<string, unknown>): Record<string, unknown> {
  if (!isWireInputShape(input)) return input;
  const a = input.agent;
  return a && typeof a === "object" && !Array.isArray(a) ? (a as Record<string, unknown>) : {};
}

/**
 * 试投前整理：统一成两段式，并把 orchestrator.task_id 换成本次投递的信封 task_id
 * （样例里的 task_id 只是示范值，不一致会被 agent 侧硬拒收进 DLQ——那是演练通道，
 * 不是试投该有的下场）。业务区若也带 task_id（链路字段），一并对齐信封。
 */
export function prepareWireInput(input: Record<string, unknown>, taskId: string): Record<string, unknown> {
  const business = businessOf(input);
  const o = input.orchestrator;
  const hadOrch = Boolean(o && typeof o === "object" && !Array.isArray(o));
  let aligned = business;
  const bizTid = business.task_id;
  // 只对齐「没人动过」的 task_id：样例默认两区同值，或全新按契约造的数据；
  // 用户手改的业务 task_id（如 reporting 试投指真实台账任务）保留原值。
  if (typeof bizTid === "string" && (!hadOrch || bizTid === (o as Record<string, unknown>).task_id)) {
    aligned = { ...business, task_id: taskId };
  }
  const orch: Record<string, unknown> = hadOrch ? { ...(o as Record<string, unknown>) } : {};
  orch.task_id = taskId;
  return { orchestrator: orch, agent: aligned };
}

function typeMatches(value: unknown, type: string): boolean {
  switch (type) {
    case "string":
      return typeof value === "string";
    case "number":
    case "integer":
      return typeof value === "number" && Number.isFinite(value);
    case "boolean":
      return typeof value === "boolean";
    case "array":
      return Array.isArray(value);
    case "object":
      return Boolean(value) && typeof value === "object" && !Array.isArray(value);
    case "null":
      return value === null;
    default:
      return true; // 契约里出现没见过类型时不拦人
  }
}

/**
 * 本机预校验（v3：advisory 口径）：必填、类型、枚举、可空、const 固定值，以及「契约里没有的字段」。
 * 全部只出 warn——v3 起业务 input 字段按需填写，服务端与 agent 都不因这些拒收；
 * 这里的提示与后端回执里的 ``advisory_warnings`` 是同一件事的本机预览。
 */
export function validateMockInput(
  input: Record<string, unknown>,
  fields: MockField[],
): MockIssue[] {
  const issues: MockIssue[] = [];
  const declared = new Set(fields.map((f) => f.name));

  for (const f of fields) {
    const has = Object.prototype.hasOwnProperty.call(input, f.name);
    if (!has) {
      if (f.required) issues.push({ field: f.name, message: t("util.mockRequiredMissing"), level: "warn" });
      continue;
    }
    const v = input[f.name];
    if (v === null) {
      if (f.nullable === false)
        issues.push({ field: f.name, message: t("util.mockNullNotAllowed"), level: "warn" });
      continue;
    }
    if (!typeMatches(v, f.type)) {
      issues.push({ field: f.name, message: t("util.mockWrongType", { type: f.type }), level: "warn" });
      continue;
    }
    if (f.enum && f.enum.length && !f.enum.some((e) => e === v)) {
      issues.push({
        field: f.name,
        message: t("util.mockEnumOnly", { values: f.enum.map((e) => JSON.stringify(e)).join(" / ") }),
        level: "warn",
      });
      continue;
    }
    if (f.const !== undefined && f.const !== v) {
      issues.push({ field: f.name, message: t("util.mockFixedByBackend", { value: JSON.stringify(f.const) }), level: "warn" });
    }
  }

  for (const key of Object.keys(input)) {
    if (!declared.has(key))
      issues.push({ field: key, message: t("util.mockUnknownField"), level: "warn" });
  }
  return issues;
}

/** 发送历史（本机 localStorage，页面上要标成「本机记录」，不是服务端记录） */
export interface SendRecord {
  at: number;
  agent: string;
  mode_key: string;
  task_id: string;
  outcome: "sent" | "rejected" | "empty" | "no_endpoint" | "failed";
  note: string;
}

const HISTORY_KEY = "iqe.debug.history.v1";
const HISTORY_MAX = 12;

export function readHistory(): SendRecord[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((r): r is SendRecord => Boolean(r) && typeof r === "object" && "mode_key" in r);
  } catch {
    return [];
  }
}

export function pushHistory(rec: SendRecord): SendRecord[] {
  const list = [rec, ...readHistory()].slice(0, HISTORY_MAX);
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(list));
  } catch {
    /* 隐私模式等场景写不进去，历史只在内存里 */
  }
  return list;
}

export function clearHistory(): void {
  try {
    localStorage.removeItem(HISTORY_KEY);
  } catch {
    /* ignore */
  }
}
