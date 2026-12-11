# checkpoints-page.css — 旁路文档（CheckpointsPage.vue 的 scoped 样式）

## 为什么抽出来（2026-12-11 F6）

CheckpointsPage.vue 原本 1411 行，其中 `<style scoped>` 占 533 行（L878-1411），
页面逻辑被样式淹没。抽到独立 CSS 后 SFC 只剩 script + template（878 行），
样式经 `<style scoped src="./checkpoints-page.css"></style>` 引入——
**scoped 属性保留**，作用域隔离语义与内联写法完全一致（vite/Vue SFC 原生支持）。

## 约定

- 样式内容零改动，纯搬移；类名选择器与原来一一对应。
- 仍遵守 web-ui/AGENTS.md §4：颜色/字号/间距只读 `var(--token)`，禁止字面量。
- 修改样式改本文件；改页面结构改 `CheckpointsPage.vue`。功能口径见
  `docs/features/review-pauses.md` 与 `web-ui/docs/checkpoints-ui-testcases.md`。
