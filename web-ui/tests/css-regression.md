# css-regression.mjs — 检查点页几何回归测试

零依赖 node 脚本（`npm run test:css`），对 [CheckpointsPage.vue](../src/pages/CheckpointsPage.vue)
与 [ListItem.vue](../src/components/ui/ListItem.vue) 的 `<style scoped>` 做**规则体断言**，
拦五个实测踩过的几何陷阱（当时都「看起来对、渲染全错」，只能靠浏览器像素取证定位）：

1. **background shorthand 重置 background-clip**：`.link` 用 `background-clip: content-box` 把
   18px 按钮裁回 2px 视觉线；hover / 断点虚线一旦写 `background:` shorthand，clip 被重置回
   border-box，整条按钮被涂成粗色棒。断言：hover 只许 `background-color:`；dash 图案必须
   `background-image:` + 显式 `background-color:`。
2. **border-box 下 height:2px 被 padding 吃成 content 0 高**：按钮自身的线完全画不出来
   （只剩两端 34px 伪元素），hover 变色也画不到中间。断言：`.link` 必须 `height: 18px` +
   `padding: 8px 0` + `background-clip: content-box`。
3. **「等待审核」pill 被 chain 裁掉（2026-12-10）**：pill 绝对定位挂在入边横线下方正中
   （暂停点在入边，不在节点上——没跑过的步骤不背「等待审核」，见 CheckpointsPage.vue 头注）；
   `overflow-x: auto` 的裁剪边界是 padding box，`.chain` 底部留白不足 pill 凭空消失。
   断言：`.chain` 必须 `padding: var(--sp-32) 0 var(--sp-32)`；`.wait-pill` 必须绝对定位
   `top: calc(100% + var(--sp-40))`（挂在横线正下方、节点名行之下——挂 8px 会压住左右相邻
   节点名，2026-12-10 截图实测）；等待橙章用 `--status-orange` + `--text-inverse`；
   `.node[data-waiting` 节点面样式必须保持移除（防止「节点等审核」语义回流）。

另带两条配套断言：伪元素（`top:8px/height:2px`）与 content 线对齐；已完成步骤胶囊钮灰显
（`--text-faint`，全线 pill 一致性）。

4. **任务选择框被 max-width 截短（2026-12-10 截图反馈）**：`.select-el` 曾写 `max-width: 720px`，
   比下方链条短一截，长任务名显示不全。断言：`.select-el` 必须 `flex: 1 1 auto` 且规则体不得
   再出现 `max-width`（与链条同宽）。
5. **暂停台账行图标块高于文字、描述独占一行（2026-12-10 截图反馈）**：ListItem 增加 `dense`
   紧凑态——描述渲染进 `title-line`（省一行）、图标块传 `TILE_DENSE`（22 = 标题行行高，
   「图表与文字一样高」）、行高不钉 `--row-h` 由文字行撑出。断言：`.list-item.dense` 必须
   `min-height: 0` + `align-items: center`；`.list-item.dense .desc` 任何断点保持单行省略
   （窄屏两行规则不得回流）；模板必须含 dense 尺寸传参与 `desc-inline` 结构；`dense` 是
   prop 不是 class，必须显式 `:class="{ dense }"` 绑到根元素（否则行高规则全部落空，
   实测踩坑）；检查点页台账 ListItem 必须真的传 `dense`。
6. **SpecSwitch 悬浮说明气泡（2026-12-10）**：开关新增 `tip` / `tipAlign` 属性，hover/focus
   在开关**正下方**弹自制气泡（`content: attr(data-tip)`，与检查点页 `.link-glyph::after`
   同范式，禁用原生 title）。断言（对象 [SpecSwitch.vue](../src/components/ui/SpecSwitch.vue)）：
   气泡必须 `top: calc(100% + 8px)` 挂下方——开关在页头，挂上方会被视口顶部裁掉；
   空字符串 tip 仍会撑出空白气泡，显隐规则必须 `:not([data-tip=""])` 门控；
   `tipAlign="end"` 必须 `right: 0` 右缘贴齐向左展开（开关贴视口右缘，center 平移会探出屏幕）；
   必须含 `pointer-events: none` 与 `max-width: 280px`（长文案折行）；不得出现原生 `title`。
   页面接线防回流：CheckpointsPage 的开关必须真的传 `:tip="t('checkpoints.autoRefreshTip')"`
   （组件支持了、页面忘了用 = 用户看不到说明）。

局限：静态规则体匹配，不渲染 DOM——几何断言（线贴圆边、无冒头、pill 不与相邻节点名相撞、
dense 行图标块与文字像素级同高）仍靠 TC 文档 TC1 手测或浏览器取证；这里只保证
「陷阱写法不再回流」。改 CheckpointsPage.vue 的连线样式或 ListItem.vue 的 dense 样式时
必须跑 `npm run test:css`。
