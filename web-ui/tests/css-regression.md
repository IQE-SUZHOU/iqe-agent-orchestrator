# css-regression.mjs — 检查点页连线几何回归测试

零依赖 node 脚本（`npm run test:css`），对 [CheckpointsPage.vue](../src/pages/CheckpointsPage.vue) 的
`<style scoped>` 做**规则体断言**，拦两个 2026-12-09 实测踩过的几何陷阱（当时都「看起来对、渲染全错」，
只能靠浏览器像素取证定位）：

1. **background shorthand 重置 background-clip**：`.link` 用 `background-clip: content-box` 把
   18px 按钮裁回 2px 视觉线；hover / 断点虚线一旦写 `background:` shorthand，clip 被重置回
   border-box，整条按钮被涂成粗色棒。断言：hover 只许 `background-color:`；dash 图案必须
   `background-image:` + 显式 `background-color:`。
2. **border-box 下 height:2px 被 padding 吃成 content 0 高**：按钮自身的线完全画不出来
   （只剩两端 34px 伪元素），hover 变色也画不到中间。断言：`.link` 必须 `height: 18px` +
   `padding: 8px 0` + `background-clip: content-box`。

另带两条配套断言：伪元素（`top:8px/height:2px`）与 content 线对齐；已完成步骤胶囊钮灰显
（`--text-faint`，全线 pill 一致性）。

局限：静态规则体匹配，不渲染 DOM——几何断言（线贴圆边、无冒头）仍靠 TC 文档 TC1 手测或浏览器取证；
这里只保证「陷阱写法不再回流」。改 CheckpointsPage.vue 的连线样式时必须跑 `npm run test:css`。
