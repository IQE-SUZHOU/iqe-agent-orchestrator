/** 检查点页连线几何回归测试（零依赖，node 直跑）。
 *  拦五个实测踩过的陷阱，见旁路文档 css-regression.md 与 TC 文档 TC1/TC6。
 *  断言对象：CheckpointsPage.vue（连线/选择框）+ ListItem.vue（dense 紧凑行）。
 *  用法：npm run test:css（或 node tests/css-regression.mjs）。 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const sfcPage = readFileSync(join(root, 'src/pages/CheckpointsPage.vue'), 'utf8');
const sfcItem = readFileSync(join(root, 'src/components/ui/ListItem.vue'), 'utf8');
const sfcSwitch = readFileSync(join(root, 'src/components/ui/SpecSwitch.vue'), 'utf8');

// 取 <style scoped> 段，并抽出指定选择器的规则体（简单的花括号配对，够本页扁平 CSS 用）
function styleOf(sfc) {
  return sfc.slice(sfc.indexOf('<style scoped>'));
}
function ruleBody(sfc, selector) {
  const style = styleOf(sfc);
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
function expect(sfc, selector, bodyContains, description) {
  const body = ruleBody(sfc, selector);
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
function expectSource(sfc, needle, description) {
  if (!sfc.includes(needle)) {
    failures.push(`${description}\n  源码里应包含 ${JSON.stringify(needle)}`);
  }
}

// 陷阱一：background shorthand 会把 background-clip: content-box 重置回 border-box——
// hover / 断点虚线一旦写 shorthand，整条 18px 按钮被涂成粗色棒（实测 #0f1115 粗黑棒）。
expect(sfcPage, '.link:hover:not(:disabled):not([data-bp="true"])',
  { must: ['background-color:'], not: ['background:'] },
  '陷阱一（hover 粗色棒）：hover 只能改 background-color，不得用 background shorthand');

expect(sfcPage, '.link[data-bp="true"]',
  { must: ['background-image:', 'background-color:'], not: ['background: repeating-linear-gradient'] },
  '陷阱一（断点虚线）：dash 图案必须走 background-image + 显式 background-color，不得用 shorthand');

// 陷阱二：全局 box-sizing: border-box 下 .link 写 height:2px 会被 padding 8px×2 吃成
// content 高 0——按钮自身的线从未画出（只剩两端伪元素），hover 变色也画不到中间。
expect(sfcPage, '.link {',
  { must: ['height: 18px', 'padding: 8px 0', 'background-clip: content-box'], not: ['height: 2px'] },
  '陷阱二（content 高 0）：.link 必须 height:18px（border-box 下 content 恰 2px）+ background-clip: content-box');

// 配套断言：伪元素与按钮盒对齐（top = padding 上边 8px、高 2px），全线常驻胶囊钮。
expect(sfcPage, '.link::before,\n.link::after',
  { must: ['top: 8px', 'height: 2px'] },
  '伪元素对齐：线延伸段必须与 content 线（top 8、高 2）对齐，否则两端出现台阶/错位');

expect(sfcPage, '.link:disabled .link-glyph',
  { must: ['--text-faint'] },
  '全线 pill 一致性：已完成步骤的胶囊钮必须灰显（text-faint 仅限禁用态）');

// 陷阱三（2026-12-10）：「等待审核」pill 绝对定位挂在入边横线下方——
// chain 底部留白不足会被 overflow-x:auto 的裁剪边界（padding box）裁掉，pill 凭空消失。
expect(sfcPage, '.chain {',
  { must: ['padding: var(--sp-32) 0 var(--sp-32)'], not: ['var(--sp-32) 0 var(--sp-8)'] },
  '陷阱三（pill 被裁）：chain 底部必须给横线下方的「等待审核」pill 留白（--sp-32）');

// 配套断言：等待语义只挂在入边，节点面不许回流。
expect(sfcPage, '.wait-pill',
  { must: ['position: absolute', 'top: calc(100% + var(--sp-40))'] },
  '入边 pill：必须绝对定位挂在横线正下方、节点名行之下（挂 8px 会压住相邻节点名，2026-12-10 实测）');

expect(sfcPage, '.link[data-waiting="true"] .link-glyph',
  { must: ['--status-orange', '--text-inverse'] },
  '等待橙章：实色 status-orange + text-inverse 前景，取代命中即拆的虚线断点章');

if (styleOf(sfcPage).includes('.node[data-waiting')) {
  failures.push('节点面回归：.node[data-waiting] 样式应已移除——没跑过的节点不背「等待审核」');
}

// 陷阱四（2026-12-10 截图反馈）：任务选择框被 max-width 帽子截短，长任务名显示不全——
// 选择框必须与下方链条同宽（占满 task-bar 剩余行宽），不许再加宽度上限。
expect(sfcPage, '.select-el',
  { must: ['flex: 1 1 auto'], not: ['max-width'] },
  '陷阱四（选择框截短）：.select-el 不得设 max-width，必须 flex 占满与链条同宽');

// 陷阱五（2026-12-10 截图反馈）：暂停台账行图标块 68 高 > 文字行高，且描述独占一行——
// dense 行必须收敛行高（不钉 --row-h）、整行居中；行内描述任何断点保持单行省略。
expect(sfcItem, '.list-item.dense',
  { must: ['min-height: 0', 'align-items: center'], not: ['var(--row-h)'] },
  '陷阱五（dense 行高）：dense 行不得保留 68/88 行高，行高由文字行撑出');
expect(sfcItem, '.list-item.dense .desc',
  { must: ['white-space: nowrap', 'display: inline'] },
  '陷阱五（dense 描述换行）：窄屏两行规则不得回流到 dense 行内描述');
// dense 图标块边长 = 标题行行高（fs-row 16 × 1.4 ≈ 22.4 → 22）：「图表与文字一样高」
expectSource(sfcItem, ':size="dense ? TILE_DENSE : 68"',
  '陷阱五（图标块同高）：IconTile 必须在 dense 时传 TILE_DENSE（22 = 标题行行高）');
// dense 是 prop 不是 class，必须显式绑到根元素，否则 .list-item.dense 全部落空（实测踩坑）
expectSource(sfcItem, ':class="{ dense }"',
  '陷阱五（class 绑定）：dense prop 必须显式绑成根元素 class，规则体断言才会命中');
expectSource(sfcItem, '<span v-if="description && dense" class="desc desc-inline">',
  '陷阱五（描述并入标题行）：dense 时描述必须渲染在 title-line 内（省一行）');
// 检查点页台账行必须真的启用 dense（防止组件支持了、页面忘了用）
expectSource(sfcPage, 'dense\n          :title="pauseTitle(p)"',
  '陷阱五（页面启用）：暂停台账 ListItem 必须传 dense');

// 陷阱六（2026-12-10）：SpecSwitch 悬浮说明气泡——开关在页头贴视口右缘，
// 气泡若挂上方会被页面顶部裁掉、center 对齐会探出屏幕；空 tip 仍会撑出空白气泡。
expect(sfcSwitch, '.switch::after',
  { must: ['top: calc(100% + 8px)', 'pointer-events: none', 'max-width: 280px'] },
  '陷阱六（气泡方向）：开关气泡必须挂在正下方（页头顶部之上会被视口裁掉），且不拦截鼠标');
expect(sfcSwitch, '.switch[data-tip]:not([data-tip=""]):hover::after',
  { must: ['opacity: 1'] },
  '陷阱六（空 tip 空白泡）：气泡必须以 :not([data-tip=""]) 门控，未传 tip 时不得弹出空白泡');
expect(sfcSwitch, '.switch[data-tip-align="end"]::after',
  { must: ['right: 0'], not: ['left: 50%'] },
  '陷阱六（右缘探出）：end 对齐必须右缘贴齐向左展开，不得 center 平移探出视口');
expectSource(sfcSwitch, 'content: attr(data-tip)',
  '陷阱六（原生 title 回流）：悬浮说明必须走自制气泡，禁止用原生 title 属性');
// 页面接线防回流：检查点页开关必须真的传 tip（组件支持了、页面忘了用 = 用户看不到说明）
expectSource(sfcPage, ':tip="t(\'checkpoints.autoRefreshTip\')"',
  '陷阱六（页面接线）：检查点页 SpecSwitch 必须传 autoRefreshTip 悬浮说明');

if (failures.length) {
  console.error(`css-regression FAIL（${failures.length} 条）：\n`);
  for (const f of failures) console.error(`- ${f}\n`);
  process.exit(1);
}
console.log(`css-regression PASS：几何陷阱回归断言全过。`);
