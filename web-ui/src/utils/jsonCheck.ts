/**
 * JSON 文本校验（设置页 Agent 契约编辑器用）。
 *
 * 只做两件事：语法（JSON.parse）+ 契约（顶层必填字段是否齐全）。
 * 错误定位：V8 的报错里带 `position N` 或 `(line L column C)`，统一折算成行列，
 * 供编辑器状态条显示，无需引入编辑器依赖。
 */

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

/** 把 V8 的英文报错折成中文说明（位置信息由调用方拼到前缀里）。 */
function humanize(raw: string): string {
  const stripped = raw.replace(/\s+(in JSON )?at position \d+.*$/, "");
  const table: [RegExp, string][] = [
    [/Unexpected end of JSON input/, "JSON 未闭合（缺少 } 或 ]）"],
    [/Unterminated string/, "字符串缺少结束引号"],
    [/Expected property name or '}'/, "此处应为属性名或 }（属性名要双引号，或此处多了逗号）"],
    [/Expected double-quoted property name/, "此处应为属性名或 }（属性名要双引号，或此处多了逗号）"],
    [/Expected ',' or '}' after property value/, "属性值后缺少逗号或 }"],
    [/Expected ',' or ']' after array element/, "数组元素后缺少逗号或 ]"],
    [/Unexpected non-whitespace character after JSON/, "JSON 结束后还有多余字符"],
    [/Unexpected token (\S+)/, "出现非法字符 $1"],
  ];
  for (const [re, zh] of table) {
    if (re.test(stripped)) return stripped.replace(re, zh);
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
  if (Array.isArray(v)) return "数组";
  return typeof v === "number" ? "数字" : typeof v === "string" ? "字符串" : typeof v;
}

/**
 * 校验一段 JSON 文本。
 * @param text      编辑器内容
 * @param required  契约要求存在的顶层字段（缺失只告警，不阻止保存）
 */
export function checkJson(text: string, required: string[] = []): JsonCheck {
  if (!text.trim()) return { ...EMPTY, level: "error", message: "内容为空", line: 1, column: 1 };

  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (e) {
    const raw = (e as Error).message;
    const { line, column } = locate(text, offsetOf(raw, text));
    const where = line ? `第 ${line} 行第 ${column} 列 · ` : "";
    return { ...EMPTY, level: "error", message: where + humanize(raw), line, column };
  }

  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return {
      ...EMPTY,
      level: "error",
      message: `顶层必须是对象，当前是${typeName(value)}`,
      line: 1,
      column: 1,
    };
  }

  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj);
  const missing = required.filter((k) => !(k in obj));
  if (missing.length) {
    return {
      level: "warn",
      message: `语法合法，但缺少契约字段：${missing.join("、")}`,
      line: 0,
      column: 0,
      keys: keys.length,
      missing,
    };
  }
  return {
    level: "ok",
    message: `JSON 合法 · ${keys.length} 个顶层字段`,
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
