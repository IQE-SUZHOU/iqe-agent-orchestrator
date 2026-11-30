# Web UI 重排实施计划（首页聊天 + 侧栏功能分类）

> 依据设计规范：`架构设计/Web界面布局与色调规划-聊天页-功能页-侧栏.md`（607 行，L0 令牌 → L4 适配）。
> 本文件是**实施计划 + 落地对照表**，规范原文只定义视觉；这里定义信息架构、文件与阶段。
> 工作空间：`web-worktree`（分支 `feature/jsd_web_ui`，专用于 Web 端开发）。

## 0. 已确认的四个决策

| 决策 | 结论 |
|---|---|
| 聊天后端 | **纯前端预留**：A 型聊天 UI 完整可用，走 `ChatAdapter`；默认 mock 适配器（本地演练、会话存 localStorage），`POST /api/chat` 契约先写进 `docs/chat-contract.md`，后端就绪只换适配器 |
| 左侧导航形态 | **按规范 §3.1–§3.2 双层形态**：折叠态图标轨 72/56/48，展开态侧栏 390（品牌区 + New Session + 带文字导航 + 会话树 + 贴底设置）；≥1024 默认展开可手动折叠，<1024 强制折叠 |
| 高密度数据表 | **全部改成 ListItem 行**（弃用 `NDataTable`）；A 型正文里的表格改用规范 §5.10 的 `.spec-table`（表头 13/600 灰、单元格 14/1.6、只有横向 1px 分隔线） |
| 改造范围 | **完整重排 P0–P6**：8 个导航项 + 新增日报页 |

## 1. 信息架构（导航分类）

| 分组 | 导航项 | 路由 | 页面型 | 内容来源 |
|---|---|---|---|---|
| 对话 | **助手** | `/` | **A 型** | **新·预留聊天页**（Header + Tabs + 680 正文 + Composer） |
| 观测 | 工作台 | `/dashboard` | B 型 | 原 OverviewPage 的 KPI（`/api/totals`）+ 最近扫描摘要 + 系统摘要 + 快捷入口 |
| 任务 | 任务 | `/tasks` | B 型 | 原 OverviewPage 的 Case 列表 → ListItem + 服务端筛选（status/signal/plan_source）+ 搜索 |
| 任务 | （任务详情） | `/cases/:id` | **A 型** | 原 CaseDetailPage，按 §4.1 收窄 680；不在导航项，从任务列表进入 |
| 编排 | 计划 | `/plans` | B 型 | Workflow 注册表 + 已封存计划（都改 ListItem） |
| 观测 | 巡检 | `/scans` | B 型 | 原 OverviewPage 的扫描触发卡 + 最近扫描台账 |
| 观测 | 日报 | `/reports` | **A 型** | **新页**，接已有但前端未用的 `GET /api/daily-report?day=`，正文走 §5.10 Markdown |
| 运维 | 运行状态 | `/ops` | B 型 | 原 HealthPage（Stage 执行 / DLQ / 计数器 / 探活） |
| 编排 | Workflow 编排 | `/workflows` | 三栏画布 | **新页**：拖 12 个 agent 组 DAG，分支条件取各模式输出参数（草稿存本机 + 前端校验；后端接口未接，清单见 `docs/workflow-api.md`） |
| 运维 | Agent 设置 | `/agents` | B 型 | **新页**：12 个阶段模式的输入/输出 JSON 契约（模拟数据 + 前端 JSON 校验；后端接口未接，清单见 `docs/agent-contracts-api.md`） |
| 运维 | 设置 | `/settings` | B 型 | 原顶栏徽章下沉：`/api/config` 快照、`/metrics`、`/api/cases` 直链、主题（第二期，置灰说明） |

- 旧 `/`（总览）→ 新 `/` 是聊天页；保留 `/overview` → `/dashboard`、`/health` → `/ops` 的 legacy 重定向。
- 后端根路径 `GET /` 302 → `/ui/` 不变，因此打开站点即落到聊天页。

### 展开态侧栏（390）落地映射（规范 §3.2）

| 规范区块 | 本项目实现 |
|---|---|
| 品牌区 88 | logo 24（内联 SVG）+ 「IQE 控制台」18/700 + 黑底白字 `ORCHESTRATOR` 胶囊（10/700，圆角 4）+ 折叠按钮 18（`panel-left`，`aria-expanded`） |
| New Session 48×铺满 | 新建聊天会话（不跳转路由外的页面，直接在 `/` 上开新会话） |
| 导航项 44（图标 18 `--text-muted` + 文字 15 `--text-secondary`，当前项转 `--text` 不加蓝不填充） | 上表 7 项 |
| 分组头 32 + 右侧三个 16 图标 | 「会话」+ 搜索 / 筛选 / 新建（搜索=内联输入；筛选=全部→待回应→已完成循环；新建=同 New Session） |
| 会话行 44 / 节距 48 / 状态点 8 / 时间 12 右对齐 tabular-nums | 聊天会话列表；状态点：橙 `#f59e0b`=待回应、绿 `#22c55e`=已完成、蓝 `#4176e6`=进行中（规划值） |
| 选中行 `--surface-selected` 圆角 10 左右留 12 | 当前会话行 |
| Show N more sessions 13 | 超过 8 条时展开 |
| Settings 贴底 8 | `/settings` |

## 2. 令牌与主题（L0）

新增 `src/styles/tokens.css`（在 `main.ts` 引入），全量规范 §2 变量；`src/theme.ts` 把同一套 hex 映射给 Naive UI（仅 `NConfigProvider` / `NMessageProvider` / `NDialogProvider` 还用到 Naive 组件）。

硬约束（验收清单 §8）落进代码：

1. 每页 ≤ 1 个黑色实心 Primary（`PrimaryButton` 由 `PageHeader` 插槽承载，天然限一个）。
2. 强调色 ≤ 2 类位置：当前 Tab、可操作按钮（开关开态、发送钮）。
3. 描边单档 `--border`；输入框例外 `--border-field`。
4. 禁止渐变与彩色阴影；唯一阴影 = 焦点环 `0 0 0 3px rgba(65,118,230,.15)`。
5. 三档灰按用途取用，`--text-faint` 只做占位/禁用，不承载信息。
6. 深色主题第二期：只留 `[data-theme="dark"]` 变量覆盖位（本期不实装），设置页主题开关置灰并说明。

**先决动作（规范点名的最大风险）**：`OverviewPage.vue` 的**非 scoped** `body`/`h2`/`.muted` 全局样式必须先收口进 tokens，再换色。本期该页整体拆除，风险同时消除。

## 3. 组件层（新增 `src/components/ui/`）

| 组件 / 类 | 规范出处 | 关键规格 |
|---|---|---|
| `SideNav.vue` | §3.1 §3.2 §5.1 | 折叠 72/56/48 与展开 390 同一组件；只过渡宽度 180ms，文字 `opacity` 淡入淡出；树区是侧栏唯一滚动容器 |
| `PageLayout.vue` | §3.3 | 外壳拥有滚动：页头固定、`.page-scroll` 是主区唯一滚动容器、`.page-foot` 为底部槽位；内容列 A 型 `min(680, 100%-32)`、B 型 `min(1336, 100%-128)` 居中于**主区可用宽度** |
| `PageHeader.vue` | §5.2 | 标题 30/700 + 副标题 15 `--text-secondary`(+ⓘ) + 右侧图标按钮 + 唯一主按钮（与页头整体垂直居中，右边缘对齐内容列） |
| `TabsBar.vue` | §5.3 | 高 40，14；激活 `--accent`+600+2px 下划线，下划线宽=文字宽并与底线重叠；`role="tablist"` |
| `SectionHeader.vue` | §5.4 | 18/600 + 计数 14/400 间距 8；无分割线无底色；上下留白 48/30 |
| `ListItem.vue` + `IconTile.vue` | §5.5 | 行高 68、行间 26；IconTile 68 圆角 16 `--bg`+1px `--border` 内图标 28（全站唯一多色位置）；描述 15 `--text-muted` 单行省略；整行可点、控件区 `stopPropagation` |
| `Pill.vue` | §5.6 | `--accent-bg` + `--accent` 12/500 高 24 圆角 999 内距 `3px 9px`；只表达状态不做计数 |
| `StatusDot.vue` | §2.1 状态点 | 8px 饱和色小圆 + 文字（状态用点，标签用胶囊，两套语言不互换） |
| `SpecSwitch.vue` | §5.7 | 48×26 白圆 22 内距 2；关 `--border` / 开 `--accent`；`role="switch"` + `aria-checked` |
| 按钮类 `.btn-primary` `.btn-secondary` `.btn-icon` `.btn-round` `.btn-send` `.chip` | §5.8 | Primary 44 圆角 12 内距 `0 18` 黑底白字 15/500；Secondary 36–40 白底 1px `--border-field`；Icon 20 图标命中区 40；Send 36 圆空态 `--accent-weak`；Round 28 圆底 `#f5f6f7` |
| `StatRow.vue` | §2.3 + §2.4 | 数字 20/700 `tabular-nums` + 标签 12 灰，间距 30，无卡片无描边 |
| `EmptyState.vue` | §6.1 empty | 居中 15 灰文案 + 可选 Secondary 按钮，不画插画 |
| `.md-body` | §5.10 | 区块标题 20/700 上 32 下 20；列表 15/1.6 项间 14 悬挂缩进 24；inline code `--surface-subtle`+1px `--border-subtle`+圆角 5+`2px 5px`+0.9em；链接 `--accent-strong` |
| `.spec-table` | §5.10 表格 | 表头 13/600 `--text-muted`，单元格 14/1.6，只有横向 1px 分隔线 |
| `OperationRow` 类 `.op-row` | §5.11 | 距正文 20，图标 18 灰 hover `--text`，整行高 32 无底色；用量/时间 13 灰 tabular-nums 分组间距 16 |

图标：`src/components/icons.ts` 内联 SVG path 表 + `Icon.vue`（`currentColor`、stroke 1.75、`aria-hidden`），**不引入图标库依赖**。

`StatusTag.vue` / `StepChain.vue` 保留但换语义 token（规范 §7）。

## 4. 聊天页（A 型，首页预留）

- 结构：Header（标题 16/600「助手」+ 运行态 13 灰：`readyz` / `plan_mode`）→ Tabs（`对话` / `会话轨迹`，第二 tab 为占位说明）→ 680 滚动正文 → Composer 680×120 圆角 24 → 状态行 24 高 12 灰居中（`后端未接入 · 本地演练 · Enter 发送 · Shift+Enter 换行`）。
- 消息渲染走 `.md-body`（`marked` + `dompurify`，`src/utils/markdown.ts` 统一 sanitize）。
- 会话状态存 localStorage（`iqe.chat.sessions.v1`，上限 50 条），侧栏会话树与聊天页共享同一 store（`src/stores/chat.ts`）。
- 适配器（`src/api/chat.ts`）：

```ts
export interface ChatDelta { text?: string; done?: boolean; error?: string }
export interface ChatAdapter {
  readonly id: string;          // mock | http
  readonly label: string;       // 「本地演练」/「后端 /api/chat」
  readonly live: boolean;       // live=false → 状态行显示「后端未接入」
  send(input: string, ctx: ChatContext, signal?: AbortSignal): AsyncIterable<ChatDelta>;
}
```

  默认 `mockAdapter`（本地演练，回复里直接给出可跳转的功能页与 Case 提示）；`VITE_CHAT_BACKEND=http` 时切 `httpAdapter`（SSE）。契约细节（请求体、事件、错误码、会话持久化职责）见 `web-ui/docs/chat-contract.md`。

## 5. 阶段与验证

| 阶段 | 内容 | 验证 |
|---|---|---|
| P0 | `tokens.css` + `theme.ts` + `icons.ts`；收口旧全局样式（随 OverviewPage 拆除） | `npm run typecheck` |
| P1 | `SideNav` + `AppShell` + `PageLayout` + 路由重排与 legacy 重定向 | `npm run build` |
| P2 | `ui/` 组件全套 + 按钮/表格/正文类 | `npm run build` |
| P3 | B 型页面重排：`DashboardPage` `TasksPage` `PlansPage` `ScansPage` `OpsPage` `SettingsPage`；`CaseDetailPage` 收窄 A 型 | `npm run build` + 真实后端手工 |
| P4 | `ChatPage` + Composer + chat store + mock 适配器 + Markdown | `npm run build` + 手工 |
| P5 | `ReportsPage` 接 `GET /api/daily-report`（补前端缺口） | `npm run build` |
| P6 | 断点四档、对比度/焦点/ARIA、文档同步（`web-ui/README.md`、`docs/architecture/05`、`docs/architecture/00`）、提交 | `npm run build`、`make test`、`make ui-check` |

**后端不改**（聊天走前端预留），`make ui-check` 与 62 项测试契约不受影响。

## 6. 顺带补齐 / 顺带清理

| 项 | 处理 |
|---|---|
| `GET /api/daily-report` 前端未接 | 新增 `/reports` 页（本期） |
| `GET /api/stats` 七组分布未展示 | `/dashboard` 分布分组 + `/ops` Stage 分组（本期） |
| Case 筛选无控件 | `/tasks` 用 chip 组做 status/signal/plan_source 服务端筛选（本期） |
| `POST /api/ops/inject` 未接 | `/ops` 页内「故障注入演练」Secondary 表单（本期，可验证幂等/DLQ） |
| `api.case()` 死代码 | 删除 |
| `api/config` 被 AppShell 重复 fetch | 收敛到 `/settings` + 聊天页运行态（单一来源 store） |
| vitest / playwright 视觉回归（规范 §8.4） | 本期不引入，列为下一期 |

## 7. 实施结果（P0–P6 已完成）

提交：`d3d5163 feat(web-ui): 按新布局规范重排页面…` + `a6684c3 chore(docs,ui-check): …`（分支 `feature/jsd_web_ui`）。

已验证（全部在 web-worktree 内跑通）：

| 检查 | 结果 |
|---|---|
| `npm run build`（`vue-tsc -b` + vite） | 通过，产出 9 页 + 共享层分包（扩到 11 页后见 §7.1，仍通过） |
| `make test`（unit + contract，`PYTHONPATH` 指本 worktree 源码） | 62 passed |
| `PG_DSN=… make ui-check`（真实库 + `--empty` 两条路径） | 全绿；新增 `/api/config` `/api/plans` `/api/scans` `/api/cases` `/api/daily-report` 断言 |
| `make ui-hosting`（新增工具 `tools/hosting_smoke.py`，不连 DB/broker） | 16 项全绿：根 302 → `/ui/`、SPA 壳、`/ui/assets/*` 直出、5 条深链回落、`/ui/api/*` 不被接管、API 与探活优先、未知路径 404 |
| 视觉硬规则扫描（脚本化） | 每页 ≤1 黑色 Primary（仅 `/ops`、`/scans` 各 1）；无禁用 Naive 组件；组件内无硬编码 hex；阴影只剩焦点环与 §2.7 四档抬升令牌；`outline: none` 只剩 Composer 一处（已注释说明等效焦点环） |

与原计划的偏差（已接受，不改回）：

1. `/ops` 的「执行注入」用**黑色 Primary**（计划里写 Secondary）：它是本页唯一的主动作，
   且同一页只有它一个 Primary，配红字风险提示 + 折叠面板，避免和「刷新」按钮抢层级。
2. `ListItem` 的 `tone` 不表达「禁用/启用」（`IconTile` 的 tone 只有 neutral/accent/success/warning/danger）：
   Workflow 停用改用 `pill` 标签 + 描述里的说明，色点只承载状态语义。
3. 令牌新增 `--text-inverse`（黑底前景），规范 §2.1 未单列，但组件内不许再写 `#fff`。

仍遗留（下一期）：`make test-integration` 因 broker 拒连跑不起来（已在 AGENTS.md §11 记录）；
vitest / Playwright 视觉回归；聊天后端 `/api/chat`。

---

## 7.1 追加：2026-11-30 整理与合并

信息架构扩到 **11 页**（新增 `/workflows` Workflow 编排画布、`/agents` Agent 契约设置），本轮整理成三笔提交：

| 提交 | 内容 |
|---|---|
| `1158689` fix(web-ui) | 侧栏展开宽度真正落地（原 `.sidenav` 宽度写死 `--rail-w`，缺 `data-expanded` 规则 → 390 展开不生效）、Tab 下划线基线、页头留白、聊天运行态文案，并补回 `chat.sending.value` |
| `197b5a6` feat(web-ui) | `/workflows` 画布 + `/agents` 契约页 + `/settings` 同构重构 + `utils/dag.ts` / `utils/jsonCheck.ts` / `data/` + 三份接口缺口文档 + `--elev-*` 四档抬升令牌 |
| 本笔 docs | README / `docs/architecture/00` 页面清单同步、站名改 `IQE ORCHESTRATOR`、设计规范增补 §2.7 抬升 |

规范侧同步（真源已改，不是实现私自偏离）：

- **§2.7 抬升**：容器与画布悬浮面板允许四档中性灰阴影（`--elev-card/--elev-float/--elev-raised/--elev-selected`），
  列表行 / SectionHeader / Composer / Tab 栏这类平铺元素仍然不用抬升；§2.2 第 3 条相应改为
  「唯一允许的**带颜色**阴影是焦点环」。
- **§2.3 字号**：实现与文档本来不一致（令牌是 30/20/18/15），现已按文档改成 26/18/16/14，字体族也换成文档写的 Inter 优先栈。
- **`--fs-badge` 10 → 9px**：只作用于侧栏品牌小徽标（`SideNav`），不影响 §5.6 的 Badge（仍是 12/500）。可读性风险已知，需要时一句话就能拉回。

本轮重跑：`npm run build` 通过（11 页 + 共享层分包）；`make test` 62 passed；
`make ui-check` 真实库 + `--empty` 两条路径全绿；`make ui-hosting` 16 项全绿；
硬规则扫描：每页 ≤1 黑色 Primary、无禁用 Naive 组件、组件内无 hex、阴影只剩焦点环与四档抬升令牌、
`outline: none` 只有 Composer 与 Agent 契约编辑器两处复合输入区（均已注释说明等效焦点环）。

## 7.2 追加：2026-11-30 「点我试试」调试页（第 12 页）

- 侧栏第三组末尾新增 `/debug`「点我试试」（与 Agent 设置同级，图标复用已有 `flask`）：
  按 agent 列该 agent 的模式 → 按契约造模拟输入 → 投给这一个 agent → 看回执与 DLQ 原因原文。
- **发送通道 `POST /api/dev/agents/{stage}/send` 后端未实现**：页面按 404 走「接口未接入」分支，
  给出完整请求预览与可复制 curl，并在折叠块里保留「走现有 `/api/ops/inject`（已知会被拒）」这条真能跑的路。
  契约写在 `docs/debug-send-api.md`，缺口记进 `docs/backend-api-gaps.md` §11（含实测：monitor / triage 各投一条都是 `dlq_rows=1`，
  原因是 `payload.mode` 要短名、`input` 要满足 `required_input`）。
- 新增 `src/utils/mockGen.ts`：模拟输入生成（`const → enum[0] → 名字提示 → 类型默认`）+ 本机预校验
  （必填 / 类型 / 枚举 / 可空 / const 固定值 / 契约外字段告警）+ 本机发送历史。
  自检：拿真 `/api/agents/contracts` 的 12 组字段跑一遍，默认输入 12/12 通过本机校验。
- 合规：本页 1 个黑色 Primary（发送），行内「快发」与工具按钮一律 Secondary；列表用 ListItem 行、
  卡片用 `--elev-card`、选中行用 `--elev-selected`；JSON 编辑器是新的复合输入区（`outline: none` 已按规则 12 注释）；
  输入来源实时标注「本机按契约字段生成 / 后端下发的默认输入 / 本地兜底样例（后端未连接）/ 已手工编辑」，不拿本机造的数据冒充后端。
- 重跑：`npm run build` 通过（12 页）；`make test` 62 passed；`make ui-check` 真实库 + `--empty` 全绿；
  `make ui-hosting` 全绿（深链清单补了 `/ui/debug`）。


## 7.3 追加：2026-11-30 Event Bus 配置页（第 13 页）

- 侧栏第三组末尾（紧跟「点我试试」）新增 `/bus`「Event Bus」，图标复用已有 `inbox`：
  左列 8 个 agent 的队列行（tile 序号 + 队列 / prefetch / 绑定键 + 状态胶囊），右列编辑与回执，
  底部跨两列一张只读卡摆交换机与共享队列（`ci.cmd` / `ci.result` / `ci.event` / `ci.dlx`，`q.orch.*` / `q.audit.*` / `q.dlq`）。
- 可编辑 8 项：队列名、命令交换机、绑定键、prefetch、队列 TTL、死信交换机、死信路由键、broker 账号；
  只读展示 AMQP_URL 模板、该 agent 的模式、账号 configure/write/read 权限矩阵、HTTP 探活端口、信封 TTL。
- **两个接口后端都未实现**（实测均 `HTTP 404`）：读 `GET /api/bus/topology`、写 `PUT /api/bus/agents/{stage}`。
  页面按「先实现界面，接口后补」处理：读不到就退回 `src/data/bus-topology.ts` 这份**本机镜像**
  （逐字段抄自 `common/bus.py` 的 `AGENT_QUEUES` / `_queue_args` / `declare_topology`、`setup_broker.py` 的账号与权限矩阵、
  `run_local.sh` 的账号与端口），卡片上明写「来源：本机镜像（…）（GET /api/bus/topology → HTTP 404）」；
  下发拿 404 时回执「接口未接入（404）」，改动只存 `localStorage["iqe.bus.config.v1"]`，不伪造下发成功。
  契约写在 `docs/event-bus-api.md`，缺口记进 `docs/backend-api-gaps.md` §12。
- 契约里最该被后端看到的两条（写在 §3，页面折叠块也摆了一份）：
  ① RabbitMQ **队列参数不可变**——改队列名 / TTL / 死信参数会撞 406 `PRECONDITION_FAILED`，默认不许自动删队列（会丢在途消息）；
  ② `AGENT_QUEUES` 现在是代码常量，PUT 写完 agent 行为不变，所以契约要求先把它挪到数据文件，
  否则「配置接口」只是写了张没人读的表。
- 新增 `src/utils/busConfig.ts`：草稿存储 + 逐字段差异 + 13 条本机校验 + 跨 agent 冲突检查（规则全部取自 `bus.py` 与 `setup_broker.py` 的真实约束）。
  自检：默认 8 个 agent 的现有配置 0 告警、无冲突；13 个故意写错的用例全部被拦住；
  改动 monitor（prefetch 3 / TTL 30 秒 / 死信交换机改名）与 triage（队列名改成别人的队列）后，
  本机报出 1 个 TTL 告警、1 个死信交换机错误、1 个队列权限错误，并额外抓到「两条 agent 抢同一条队列」。
- 合规：本页 1 个黑色 Primary（下发），其余按钮 Secondary / chip；列表用 ListItem 行、卡片 `--elev-card`、选中行 `--elev-selected`；
  输入框沿用全局 `.input`（焦点环由全局 `:focus-visible` 给，本页没有 `outline: none`）；硬规则扫描 48 个文件全部通过。
- 重跑：`npm run build` 通过（13 页，`BusPage` 独立 chunk 22.82 kB）；`make test` 62 passed；
  `make ui-check` 真实库 + `--empty` 全绿；`make ui-hosting` 全绿（深链清单补了 `/ui/bus`）。
  headless DOM 抽查 `/ui/bus`：8 行队列、8 个输入框现值与 `bus.py` 一致、只读权限矩阵与共享队列表都渲染出来。

## 7.4 追加：2026-11-30 科幻风 3D 大屏（独立子应用，不属于那 13 页）

- 新增 `web-ui/bigscreen/`：URL `/bigscreen/`（dev 端口 5174，与 SPA 的 5173 分开）、独立 `index.html`、
  独立 `vite.config.ts`（`root` 指自身、`base=/bigscreen/`、产物 `web-ui/dist-bigscreen/`、proxy 含 `/ws`）、
  独立 `tsconfig.bigscreen.json` 与三条脚本（`dev:bigscreen` / `build:bigscreen` / `typecheck:bigscreen`）。
  **按要求不进现有 web ui 层级**：没有 vue-router、不引 Naive UI、不引 `/ui` 的任何组件与令牌，
  侧栏没加「大屏」入口，SPA 里也没有去大屏的链接，大屏里也没有回 `/ui` 的链接。
- 版面：顶栏（案例 / 阶段执行 / 证据 / 死信 + 编排版本 + 时钟 + 「演示补位」开关）；左列 12 个 agent 各两块
  SVG 圆弧仪表（等待处理数据量 / 处理速度）；中间 3D 拓扑画布；右列逐条流转明细 + 死信明细 + 编排口径；
  底部吞吐曲线（命令下发 / 结果回传）与「数据源与缺口」清单。
- 拓扑**取自 workflow 编排**：`GET /api/workflows/modes` 的 `default_flow`（12 节点 / 13 边 / 分支条件
  `decision==internal` `verdict==approve` `is_regression==true` + 3 条 notes），前端不自己画拓扑；
  接口不可用时退回 `src/topology.ts` 里那份 2026-11-30 实测快照，徽章会写「本机镜像（接口不可用）」。
  布局是把 order 1→9 排成 1.35 圈螺旋（半径 320，泳道 4a/5a/6a 抬高 +110、4b…8b 压低 −110），
  闸门与汇聚点的前驱表实测为 `7b ← 5b,6c`、`9 ← 6a,8b`。
- 3D 是 `src/engine3d.ts` **自写**的透视投影 + 画家算法 + 贝塞尔边 + 粒子（无 three.js 等外部依赖，离线可构建）；
  自动旋转 / 拖拽（yaw 无界、pitch 夹 −0.35..0.95）/ 滚轮缩放（距离夹 560..1700）/ 点节点出详情卡。
  全部颜色由 `paletteFromCss()` 从 `--bs-*` 变量读，TS 与组件样式里不出现第二处色值（色值只在 `theme.css`）。
- **两个实时接口后端都未实现**（实测：`GET /api/bus/queues` → 404；`ws://…/ws/bigscreen` 握手失败）：
  「每个 agent 等待处理数据量」只能演示——开着「演示补位」时仪表是**琥珀色斜纹虚线环 + 「演示」标记**，
  关掉开关显示「未接入」，两种状态都不会被当成 broker 真值；逐条流转缺失时用计数器增量造条目，
  且**只在唯一前驱时才归因**（`7b`、`9` 这种两前驱的一律标「编排层 → 该 agent」），空闲窗口的动画条目也带「演示」。
  契约写在 `docs/bigscreen-api.md`（WS 帧类型 `snapshot / agent_metrics / flow / dlq / ping`、字段口径、
  心跳与背压、`/api/bus/queues` 的形状与「broker 不可达必须 503」、可选 `/api/bigscreen/snapshot`、托管方式），
  缺口登记进 `docs/backend-api-gaps.md` §13（总览新增第 23 / 24 行，计数从 22 个未实现改为 24 个）。
- 真数据读数（本机 `:8080`，2026-11-30 19:28）：编排版本 `2026.11.30.031104`、514 案例 / 2642 阶段执行 /
  5051 证据 / 33 死信；12 行 agent 的完成 / 迟到 / 阻塞 / 均耗时 / 已下发 / 死信全部来自 `/api/stats` 与 `/api/counters`
  （页脚写明「按 stage 计，同 stage 的多模式共用读数」，三个闸门共用 523 是真实现象不是 bug）。
- 自检：`typecheck:bigscreen` 与 `build:bigscreen` 通过（105.96 kB JS / gzip 41.36 kB，12.75 kB CSS）；
  `topology.ts` 本机跑一遍得 12 节点 / 13 边、0 条悬空边、前驱表与分支标注 5 条齐全；
  headless DOM 抽查 `/bigscreen/`：12 个 mode key 齐全、24 个仪表 SVG、canvas 已建、
  「轮询 2s（WS 未接入）」「未实现（实测握手失败）」「GET /api/bus/queues」「演示」「未接入」这些诚实标记都在页面上；
  1920×1080 截图像素统计确认画布真在画东西（青蓝 ≈9.9k、流绿 ≈2.0k、危险红 ≈3.0k 像素，中央区域蓝通道分布有层次）。
- 主 SPA 无回归：`npm run build` 13 页通过；`make test` 62 passed；`make ui-check`（真实库 + `--empty`）与
  `make ui-hosting` 全绿。**没有**往 `api_contract_check.py` / `hosting_smoke.py` 加断言——接口与挂载都还不存在，
  提前加会让门禁直接红；后端按 `docs/bigscreen-api.md` §7 落地后再补。
