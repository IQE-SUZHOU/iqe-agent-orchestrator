/**
 * JSON 文本校验（设置页 Agent 契约编辑器用）。
 *
 * 只做两件事：语法（JSON.parse）+ 契约（必填字段是否齐全）。
 * v3 两段式口径：内容带 orchestrator/agent 区时，必填核在 agent 区（并要求 orchestrator.task_id）；
 * 纯扁平内容按顶层核——旧存量形状兼容。
 * 错误定位：V8 的报错里带 `position N` 或 `(line L column C)`，统一折算成行列，
 * 供编辑器状态条显示，无需引入编辑器依赖。
 */

import { isEn, t } from "../i18n";

export type CheckLevel = "ok" | "warn" | "error";

export interface JsonCheck {
  level: CheckLevel;
  /** 一句话结论（可直接显示） */
  message: string;
  /** 1-based；ok 时为 0 */
  line: number;
  column: number;
  /** 顶层字段数 */
  keys: number;
  /** 缺失的契约字段 */
  missing: string[];
}

const EMPTY: JsonCheck = { level: "ok", message: "", line: 0, column: 0, keys: 0, missing: [] };

/** 把 V8 的英文报错换成本地语言的说明（位置信息由调用方拼到前缀里）。
 *  表里存键；`$1` 交给 replace 的回调填进 `{tok}` 占位符。 */
function humanize(raw: string): string {
  const stripped = raw.replace(/\s+(in JSON )?at position \d+.*$/, "");
  const table: [RegExp, string][] = [
    [/Unexpected end of JSON input/, "util.jsonUnclosed"],
    [/Unterminated string/, "util.jsonUnterminatedString"],
    [/Expected property name or '}'/, "util.jsonBadPropertyName"],
    [/Expected double-quoted property name/, "util.jsonBadPropertyName"],
    [/Expected ',' or '}' after property value/, "util.jsonMissingCommaValue"],
    [/Expected ',' or ']' after array element/, "util.jsonMissingCommaArray"],
    [/Unexpected non-whitespace character after JSON/, "util.jsonTrailingChars"],
    [/Unexpected token (\S+)/, "util.jsonBadToken"],
  ];
  for (const [re, key] of table) {
    if (re.test(stripped)) {
      return stripped.replace(re, (whole, group?: string) => t(key, { tok: group ?? whole }));
    }
  }
  return stripped;
}

/** 从报错文本里取字符偏移；取不到时返回 -1。 */
function offsetOf(raw: string, text: string): number {
  const pos = raw.match(/position (\d+)/);
  if (pos) return Number(pos[1]);
  const lc = raw.match(/line (\d+) column (\d+)/);
  if (!lc) return -1;
  const line = Number(lc[1]);
  const column = Number(lc[2]);
  const lines = text.split("\n");
  let offset = 0;
  for (let i = 0; i < line - 1 && i < lines.length; i += 1) offset += lines[i].length + 1;
  return offset + column - 1;
}

/** 字符偏移 → 行列（1-based）。 */
function locate(text: string, offset: number): { line: number; column: number } {
  if (offset < 0) return { line: 0, column: 0 };
  const before = text.slice(0, offset);
  const line = before.split("\n").length;
  const column = offset - before.lastIndexOf("\n");
  return { line, column: Math.max(1, column) };
}

function typeName(v: unknown): string {
  if (v === null) return "null";
  if (Array.isArray(v)) return t("util.typeArray");
  return typeof v === "number" ? t("util.typeNumber") : typeof v === "string" ? t("util.typeString") : typeof v;
}

/**
 * 校验一段 JSON 文本。
 * @param text      编辑器内容
 * @param required  契约要求存在的业务字段（缺失只告警，不阻止保存；两段式时核 agent 区）
 */
export function checkJson(text: string, required: string[] = []): JsonCheck {
  if (!text.trim())
    return { ...EMPTY, level: "error", message: t("util.jsonEmpty"), line: 1, column: 1 };

  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (e) {
    const raw = (e as Error).message;
    const { line, column } = locate(text, offsetOf(raw, text));
    const where = line ? t("util.jsonPosition", { line, column }) : "";
    return { ...EMPTY, level: "error", message: where + humanize(raw), line, column };
  }

  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return {
      ...EMPTY,
      level: "error",
      message: t("util.jsonTopLevelMustBeObject", { type: typeName(value) }),
      line: 1,
      column: 1,
    };
  }

  const obj = value as Record<string, unknown>;
  // v3 两段式口径：出现任一区键即按「完整 MQ 报文」核——契约必填落在 agent 区，
  // orchestrator 区额外要求示范性的 task_id；纯扁平旧形状保持旧行为（存量定制兼容）。
  let scope = obj;
  let extraMissing: string[] = [];
  if ("agent" in obj || "orchestrator" in obj) {
    const a = obj.agent;
    if (!a || typeof a !== "object" || Array.isArray(a)) {
      return {
        level: "warn",
        message: t("util.jsonIncompleteWire"),
        line: 0,
        column: 0,
        keys: Object.keys(obj).length,
        missing: [],
      };
    }
    scope = a as Record<string, unknown>;
    const o = obj.orchestrator;
    const tid = o && typeof o === "object" && !Array.isArray(o) ? (o as Record<string, unknown>).task_id : undefined;
    if (typeof tid !== "string" || !tid) extraMissing = ["orchestrator.task_id"];
  }
  const keys = Object.keys(scope);
  const missing = [...extraMissing, ...required.filter((k) => !(k in scope))];
  if (missing.length) {
    return {
      level: "warn",
      // 分隔符也分语言：中文顿号，英文逗号
      message: t("util.jsonMissingContractFields", { fields: missing.join(isEn() ? ", " : "、") }),
      line: 0,
      column: 0,
      keys: keys.length,
      missing,
    };
  }
  return {
    level: "ok",
    message: t("util.jsonOk", { n: keys.length }),
    line: 0,
    column: 0,
    keys: keys.length,
    missing: [],
  };
}

/** 格式化：解析失败返回 null（调用方保持原文）。 */
export function formatJson(text: string): string | null {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}
