# 检查点页 UI 测试用例（review-pauses 收尾版）

> 覆盖 2026-12-09 会话落地的四类改动：断点点击目标改入边横线、连线几何贴合、
> ghost 胶囊钮 + 白底气泡 tooltip、首次聚光灯引导；以及断点引擎闭环回归。
> 2026-12-10 增补：入边历史暂停章（TC7）与台账历史可达（TC8）——解决
> 「断点一次性命中即拆后，任务跑完回看看不出哪里停过」。
> 本文已脱敏：不含密码 / token / 账号 / 用户名 / 内网 IP，一律以 localhost 与占位符表述。

环境约定：

| 项 | 值 |
|---|---|
| 前端入口 | `http://localhost:8080/ui/checkpoints`（编排层托管 dist/） |
| 开关 | 编排进程需带 `REVIEW_PAUSES_ENABLED=true`（cfg import 时定型，改 env 必须重启） |
| 数据 | 触发一轮扫描（巡检页主按钮或 `POST /api/scan`）产出任务 |

---

## TC1 阶段链几何（线贴圆、无粗棒）

**前置**：任选一条有 plan_steps 的任务。

1. 链上每段横线两端必须与相邻圆圈边缘相接，无缺口、无冒头
   （实现：横线按钮 ::before/::after 各延伸一个圆直径钻入圆下，圆 z-index=2 截线）。
2. 未设断点的线中点常驻 ghost 胶囊钮：白底描边圆章 + pause 图标；已完成步骤的为灰显禁点。
3. 悬停任一可点横线：整条线变为 accent 色且保持 ~2px 等高（不得出现整段变高的色块——
   回归陷阱：hover 用 `background:` shorthand 会重置 `background-clip: content-box`，
   必须用 `background-color`）；变色区必须延伸到两侧圆边。
4. 步骤名宽度不影响 1~3（取 "reproduction" 这类长名字任务验证）。

## TC2 气泡 tooltip

1. 悬停可点横线：线上方浮出白底 1px 描边气泡，文案「在 {步骤} 前设断点」，不被链容器裁剪。
2. 已设断点的线悬停：文案为「拆掉 {步骤} 前的断点」。
3. 已完成步骤的横线禁点，无「设/拆断点」气泡；若挂有历史暂停章（见 TC7），悬停显示历史 tooltip。

## TC3 首次聚光灯引导

1. 清 `localStorage`（键 `iqe.ui.chainTourSeen`）后刷新：出现暗色遮罩 + 挖窗罩住整条链 +
   下方白色说明卡（标题「怎么在链上设断点？」+「知道了」按钮）。
2. 点「知道了」或遮罩任意处：遮罩关闭，localStorage 写入记忆键。
3. 再次刷新：引导不再出现。

## TC4 断点设/拆闭环（引擎联动）

**前置**：编排层带 `REVIEW_PAUSES_ENABLED=true`（见环境约定；开关关闭时引擎忽略断点行，
表现为 bp 滞留表中、任务跑完 closed、无暂停记录——2026-12-09 已实测踩坑）。

1. 任务出现后、目标步骤派发前，点该步骤入边横线：toast「断点已设：{步骤}」，线变 accent 虚线。
2. 引擎推进到该步：暂停（任务 waiting_review，链上圆圈出现等待章，待复核列表 +1），
   一次性断点命中即拆（bp 列表清空，再点同一线报 breakpoint_not_found 为正确语义）。
3. 展开暂停行填复核人，confirm 投递：toast「决定已投递，任务恢复中」，任务从该步继续至终态。
4. override 路径：粘贴合法覆盖 JSON 改判——任务走回炉路由后终态（口径见 D4 演示脚本）。

## TC5 守卫

1. 已完成步骤的横线：禁点（前端 disabled + 后端 step_already_completed 409 双保险）。
2. 任务 closed 后点横线：后端 409 `{code:"task_not_advancing", status:"closed"}`，
   toast 按当前界面语言出文案（中文「task 处于 closed，不再自动推进，不设断点」/英文
   "Task is closed; it no longer auto-advances, so no breakpoints"）——切英文不再漏翻（2026-12-10 修复）。
3. waiting_review 任务点横线：同上 409 task_not_advancing，toast 文案随语言切换。
4. 开关关闭（REVIEW_PAUSES_ENABLED 未设）时：设断点接口仍可用，但引擎不命中不删行（R0）——
   属已知口径，不算 bug；dev 启动必须显式带开关。

## TC6 回归门禁（提交前全绿）

| 命令 | 期望 |
|---|---|
| `cd web-ui && npm run test:css` | 连线几何回归断言全过（拦 background-clip 重置、border-box content 0 高两个陷阱，见 [tests/css-regression.md](../tests/css-regression.md)） |
| `cd web-ui && npm run build` | vue-tsc 全量类型检查 + vite 构建通过 |
| i18n 双语字典 | zh/en 键数一致（本页新增 tourTitle/tourBody/tourOk/linkDone 等） |
| `pytest orchestrator/tests/test_review_pauses.py -q` | 全绿（16 条，开关在用例内显式开启） |
| `SVC=demo-d4` 演示脚本（专用演示库） | 15/15 PASS：断点命中 → 暂停 → confirm/override → closed |

---

## TC7 入边历史暂停章（2026-12-10）

**前置**：一个任务设过断点并走到了终态（断点命中 → 复核 → closed；数据可由 TC4 产出）。

1. 链上曾命中断点的入边出现深灰浅底「×1」章（视觉三态区分：非 accent 蓝、
   非禁用灰显 text-faint、非等待橙——历史是信息不是操作，不用 accent）。
2. 悬停历史章（禁用边也可悬停）：气泡「在 {步骤} 前曾暂停 ×{n} · 最近 {时间} · {动作}」，
   动作取复核 decision（确认放行 / 改判放行 / 废弃任务）。
3. 同一步骤暂停复核两次 → ×2，气泡取最近一次的时间与动作。
4. 该边挂着未命中的断点（蓝虚线）时不显示历史章（断点优先）；命中拆掉后历史章恢复。
5. 该步正在等待审核（橙章 + 「等待审核」pill）时不显示历史章。

## TC8 台账历史可达（2026-12-10）

1. 选一个终态任务（closed / closed_rejected / blocked）：tab 自动切「全部」，
   列表只显示该任务的暂停记录（含「已完成 · confirm/override/reject」标签与复核时间）。
2. 「待复核」tab 保持全局收件箱口径不变（显示所有任务的 waiting，含其他任务）。
3. 终态任务在「全部」tab 无记录时空态文案为「该任务暂无暂停记录」
   （区别于全局「暂无暂停记录」——此前终态任务停在待复核 tab 显示空，被误读成没暂停过）。
4. 进行中 / 等待审核的任务不自动切 tab（保持「待复核」）。
5. i18n：新增键 `checkpoints.histTip`、`checkpoints.emptyPausesTask`，zh/en 双语齐全。

---

历史背景与实现要点见旁路文档与设计稿：`docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md`
（该目录本地留存，不入库）。
