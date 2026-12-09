/** 检查点页连线几何回归测试（零依赖，node 直跑）。
 *  拦两个 2026-12-09 实测踩过的陷阱，见旁路文档 css-regression.md 与 TC 文档 TC1/TC6。
 *  用法：npm run test:css（或 node tests/css-regression.mjs）。 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const sfc = readFileSync(join(root, 'src/pages/CheckpointsPage.vue'), 'utf8');

// 取 <style scoped> 段，并抽出指定选择器的规则体（简单的花括号配对，够本页扁平 CSS 用）
const style = sfc.slice(sfc.indexOf('<style scoped>'));
function ruleBody(selector) {
  const i = style.indexOf(selector);
  if (i === -1) return null;
  const open = style.indexOf('{', i);
  let depth = 0, end = open;
  for (; end < style.length; end++) {
    if (style[end] === '{') depth++;
    else if (style[end] === '}') { depth--; if (depth === 0) break; }
  }
  return style.slice(open + 1, end);
}

const failures = [];
function expect(selector, bodyContains, description) {
  const body = ruleBody(selector);
  if (body === null) {
    failures.push(`选择器丢失：${selector}`);
    return;
  }
  for (const needle of bodyContains.must ?? []) {
    if (!body.includes(needle)) {
      failures.push(`${description}\n  期望 ${selector} 内含 ${JSON.stringify(needle)}，实际规则体：${body.trim()}`);
    }
  }
  for (const needle of bodyContains.not ?? []) {
    if (body.includes(needle)) {
      failures.push(`${description}\n  ${selector} 不应再含 ${JSON.stringify(needle)}，实际规则体：${body.trim()}`);
    }
  }
}

// 陷阱一：background shorthand 会把 background-clip: content-box 重置回 border-box——
// hover / 断点虚线一旦写 shorthand，整条 18px 按钮被涂成粗色棒（实测 #0f1115 粗黑棒）。
expect('.link:hover:not(:disabled):not([data-bp="true"])',
  { must: ['background-color:'], not: ['background:'] },
  '陷阱一（hover 粗色棒）：hover 只能改 background-color，不得用 background shorthand');

expect('.link[data-bp="true"]',
  { must: ['background-image:', 'background-color:'], not: ['background: repeating-linear-gradient'] },
  '陷阱一（断点虚线）：dash 图案必须走 background-image + 显式 background-color，不得用 shorthand');

// 陷阱二：全局 box-sizing: border-box 下 .link 写 height:2px 会被 padding 8px×2 吃成
// content 高 0——按钮自身的线从未画出（只剩两端伪元素），hover 变色也画不到中间。
expect('.link {',
  { must: ['height: 18px', 'padding: 8px 0', 'background-clip: content-box'], not: ['height: 2px'] },
  '陷阱二（content 高 0）：.link 必须 height:18px（border-box 下 content 恰 2px）+ background-clip: content-box');

// 配套断言：伪元素与按钮盒对齐（top = padding 上边 8px、高 2px），全线常驻胶囊钮。
expect('.link::before,\n.link::after',
  { must: ['top: 8px', 'height: 2px'] },
  '伪元素对齐：线延伸段必须与 content 线（top 8、高 2）对齐，否则两端出现台阶/错位');

expect('.link:disabled .link-glyph',
  { must: ['--text-faint'] },
  '全线 pill 一致性：已完成步骤的胶囊钮必须灰显（text-faint 仅限禁用态）');

if (failures.length) {
  console.error(`css-regression FAIL（${failures.length} 条）：\n`);
  for (const f of failures) console.error(`- ${f}\n`);
  process.exit(1);
}
console.log('css-regression PASS：几何陷阱回归断言全过（4 组规则体核验）。');
