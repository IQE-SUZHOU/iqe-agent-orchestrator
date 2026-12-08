/** i18n 自检（离线、无依赖、不改任何文件）：
 *
 *   1. 词典形状：每个键必须同时有 zh 与 en，且都非空；
 *   2. 一个键只属于一张表（重复 = 后写的会静默覆盖前一个）；
 *   3. 页面/组件/接口/工具里不许留硬编码中文文案（注释除外）——
 *      否则切到 English 那一处还是中文；
 *   4. 代码里 t("…") 引用的键必须在某张词典里存在（拼错的键会在界面上显示成键名）。
 *
 * 不检查 src/data/：那里是后端契约正文的镜像（stage-contracts.json），翻译它等于伪造后端文本。
 * 用法：npm run i18n-check
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const SRC = new URL("../src/", import.meta.url).pathname;
const HAN = /[\u4e00-\u9fff]/;

function walk(dir, filter) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) continue;
    if (statSync(p).isDirectory()) out.push(...walk(p, filter));
    else if (filter(p)) out.push(p);
  }
  return out;
}

/** 去掉注释，只留下「会被渲染或被执行的文字」。
 *
 *  逐行找 `//` 是错的：词典值里写 `http://host` 就会被拦腰截断，
 *  于是「条目不完整」的假报警盖住了真问题。这里改成一遍词法扫描：
 *  字符串 / 模板串内部的 // 与 /* 不算注释，注释里的字符用空格填掉（保住行号）。 */
function stripComments(text, isVue) {
  const src = text;
  const out = new Array(src.length);
  const n = src.length;
  let i = 0;
  // 状态机：code / dq / sq / tpl / line / block / html
  let state = "code";
  const blank = (from, to) => {
    for (let k = from; k < to; k += 1) out[k] = src[k] === "\n" ? "\n" : " ";
  };
  while (i < n) {
    const c = src[i];
    const two = src.slice(i, i + 2);
    if (state === "code") {
      if (two === "//") {
        let j = i + 2;
        while (j < n && src[j] !== "\n") j += 1;
        blank(i, j);
        i = j;
        continue;
      }
      if (two === "/*") {
        let j = i + 2;
        while (j < n && src.slice(j, j + 2) !== "*/") j += 1;
        blank(i, Math.min(j + 2, n));
        i = Math.min(j + 2, n);
        continue;
      }
      if (isVue && two === "<!") {
        // 只处理 HTML 注释；<!doctype 之类不含汉字，扫到 --> 就继续
        const end = src.indexOf("-->", i + 4);
        if (end > -1) {
          blank(i, end + 3);
          i = end + 3;
          continue;
        }
      }
      if (c === '"' || c === "'" || c === "`") {
        state = c === '"' ? "dq" : c === "'" ? "sq" : "tpl";
        out[i] = c;
        i += 1;
        continue;
      }
      out[i] = c;
      i += 1;
      continue;
    }
    if (state === "line") {
      // 不会进入：行注释在上面一次性吃掉
      state = "code";
      continue;
    }
    // 字符串态：吃掉转义，遇到同类引号才出来；换行仍在串里（模板串）
    const quote = state === "dq" ? '"' : state === "sq" ? "'" : "`";
    if (c === "\\") {
      out[i] = src[i];
      if (i + 1 < n) out[i + 1] = src[i + 1];
      i += 2;
      continue;
    }
    if (c === quote) {
      state = "code";
    }
    out[i] = src[i];
    i += 1;
  }
  return out.join("");
}

const fails = [];
const warns = [];

/* ─────────────────────────── 1 & 2：词典 ─────────────────────────── */

const dictFiles = walk(SRC, (p) => /\/i18n\/dicts\/[^/]+\.ts$/.test(p)).sort();
if (!dictFiles.length) fails.push("词典目录里一个文件都没有：src/i18n/dicts/*.ts");

const entryRe =
  /"([^"]+)"\s*:\s*\{\s*zh\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*en\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*\}/g;
const owner = new Map(); // key -> file
const allKeys = new Set();

for (const file of dictFiles) {
  const rel = relative(SRC, file);
  const text = readFileSync(file, "utf8");
  const bare = stripComments(text, false);
  const ns = rel.replace(/^i18n\/dicts\//, "").replace(/\.ts$/, "");
  let count = 0;
  for (const m of bare.matchAll(entryRe)) {
    const [, key, zh, en] = m;
    count += 1;
    allKeys.add(key);
    if (!zh.trim() || !en.trim()) fails.push(`${rel}: 「${key}」的 zh 或 en 是空串`);
    if (owner.has(key)) fails.push(`${rel}: 「${key}」重复定义（已存在于 ${owner.get(key)}）`);
    else owner.set(key, rel);
    if (!key.startsWith(`${ns}.`) && !key.startsWith("common.")) {
      warns.push(`${rel}: 「${key}」的前缀不是本文件命名空间 ${ns}.`);
    }
  }
  // 「zh: "」出现次数 ≠ 匹配到的完整条目数 → 有条目写坏了（单引号 / 模板串 / 少字段）。
  // 只数后面紧跟双引号的，`satisfies Record<string, { zh: string; en: string }>` 这类类型标注不算条目。
  const zhMarks = (bare.match(/\bzh\s*:\s*"/g) || []).length;
  if (zhMarks !== count) {
    fails.push(
      `${rel}: 有 ${zhMarks} 处「zh:」但只有 ${count} 处是完整条目；条目必须写成 { zh: "…", en: "…" }（双引号）`,
    );
  }
  const enMarks = (bare.match(/\ben\s*:\s*"/g) || []).length;
  if (enMarks !== count) fails.push(`${rel}: 有 ${enMarks} 处「en:」但完整条目只有 ${count} 处；zh/en 必须成对`);
}

/* ─────────────────── 3：界面里不许留硬编码中文 ─────────────────── */

const copyFiles = walk(SRC, (p) => {
  if (/\.d\.ts$/.test(p)) return false;
  if (/\/i18n\//.test(p)) return false; // 词典本身当然有中文
  if (/\/data\//.test(p)) return false; // 后端契约正文的镜像，不翻译
  return /\.(vue|ts)$/.test(p);
});

// 按文件汇总，别一刷屏就截断——迁移时要知道「还剩哪几个文件、各多少处」。
const byFile = new Map(); // rel -> { count, samples }
for (const file of copyFiles) {
  const rel = relative(SRC, file);
  const isVue = file.endsWith(".vue");
  const original = readFileSync(file, "utf8").split("\n");
  const bare = stripComments(readFileSync(file, "utf8"), isVue).split("\n");
  bare.forEach((line, i) => {
    if (!HAN.test(line)) return;
    // 显式豁免：行尾写 `i18n-allow` 表示这一处的中文是**数据**不是文案
    // （典型：聊天快捷入口的 kw 匹配词——用户用中文搜也得命中）。
    if (/i18n-allow/.test(original[i] || "")) return;
    // 纯 CSS 属性名/类名里不会有汉字；这里就是文案漏搬进词典
    let rec = byFile.get(rel);
    if (!rec) byFile.set(rel, (rec = { count: 0, samples: [] }));
    rec.count += 1;
    if (rec.samples.length < 2) rec.samples.push(`${i + 1} 行「${line.trim().slice(0, 60)}」`);
  });
}
const offenders = [...byFile.values()].reduce((n, r) => n + r.count, 0);
for (const [rel, rec] of [...byFile].sort((a, b) => b[1].count - a[1].count)) {
  fails.push(`${rel}: 还有 ${rec.count} 处硬编码中文（例：${rec.samples.join("；")}）`);
}

/* ───────────────── 4：t("…") 引用的键必须存在 ───────────────── */

const used = new Map(); // key -> [文件…]
for (const file of copyFiles) {
  const text = stripComments(readFileSync(file, "utf8"), file.endsWith(".vue"));
  for (const m of text.matchAll(/\bt\(\s*"([^"]+)"/g)) {
    const key = m[1];
    if (!used.has(key)) used.set(key, []);
    used.get(key).push(relative(SRC, file));
  }
}
for (const [key, files] of used) {
  if (!allKeys.has(key)) fails.push(`t("${key}") 在任何词典里都不存在（来自 ${files.join(", ")}）`);
}

/* ─────────────────────────── 结论 ─────────────────────────── */

const langs = { zh: 0, en: 0 };
for (const file of dictFiles) {
  const bare = stripComments(readFileSync(file, "utf8"), false);
  for (const m of bare.matchAll(entryRe)) {
    if (m[2].trim()) langs.zh += 1;
    if (m[3].trim()) langs.en += 1;
  }
}

console.log(`词典文件 ${dictFiles.length} 个，键 ${allKeys.size} 个（zh ${langs.zh} / en ${langs.en}）`);
console.log(`代码里引用 t() 的键 ${used.size} 个，检查的界面文件 ${copyFiles.length} 个`);
for (const w of warns) console.log(`提示：${w}`);
if (fails.length) {
  for (const f of fails) console.log(`失败：${f}`);
  console.log(`结果：${fails.length} 项不合格`);
  process.exit(1);
}
console.log("结果：全部通过（zh/en 成对、无重复键、界面里没有硬编码中文、t() 的键都存在）");
