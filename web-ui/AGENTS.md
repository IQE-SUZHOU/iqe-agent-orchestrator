# web-ui — AGENTS.md

IQE CI 分诊编排控制台的 **前端子项目**。本文件是这个目录的施工规范：动手前先读它，冲突时以「设计规范」为准。

---

## 1. 这个子项目是什么

| 事实 | 说明 |
| --- | --- |
| 技术栈 | Vue 3.5 + Naive UI 2.45 + vue-router 4.6 + Vite 5.4 + TypeScript 5.6（strict） |
| 形态 | 纯 SPA，**没有 Node 运行时、没有 SSR**。`npm run build` 出 `dist/` |
| 托管方式 | orchestrator（FastAPI）用 `mount_web_ui()` 把 `dist/` 挂到 **`/ui/*`**（最后挂载）；`GET /` → 302 → `/ui/`；`SERVER_PREFIXES`（`/api` `/healthz` `/readyz` `/metrics` `/docs` `/openapi.json`）不回退到 SPA |
| 路由基址 | `createWebHistory("/ui/")` + vite `base: "/ui/"`，两边必须一致 |
| 开发模式 | `npm run dev` 跑 :5173，`/api` `/healthz` `/readyz` `/metrics` 由 vite 代理到本机 :8080 的 orchestrator |
| 设计规范（唯一真源） | `/home/amd/sut-target-os/架构设计/Web界面布局与色调规划-聊天页-功能页-侧栏.md` |
| 本期实施计划 | `web-ui/REDESIGN-PLAN.md`（决策表、信息架构、P0–P6 阶段） |
| 聊天契约 | `web-ui/docs/chat-contract.md` |

**Naive UI 只保留三处**：`NConfigProvider`（主题覆盖）、`NMessageProvider`、`NDialogProvider`。页面主体一律走 `tokens.css` + `src/components/ui/*` 自研组件。

---

## 2. 目录与分层

```
src/
  styles/tokens.css      L0 设计令牌 + 唯一全局样式层（按钮/输入/chip/pill/kv/list/fold/md-body/skeleton/断点）
  theme.ts               Naive UI 的 themeOverrides（浅色）
  components/
    AppShell.vue         L1 外壳：左侧栏/图标轨 + 主区（主区自身不滚动）
    SideNav.vue          L1 双层侧栏：折叠图标轨(72/56/48) ↔ 展开全功能侧栏(390)
    icons.ts             内联 SVG 图标表（不引图标库）
    ui/*.vue             L3 组件：PageLayout PageHeader SectionHeader ListItem IconTile
                         Icon StatusTag SpecSwitch TabsBar StatRow EmptyState
  pages/*.vue            L2 页面（路由级，懒加载）
  api/client.ts          JSON API 客户端（ApiError）
  api/types.ts           与 orchestrator 响应形状一一对应
  api/chat.ts            聊天适配器（http 缺省 / mock 演练）+ 助手可用性探测，首页聊天的后端边界
  stores/chat.ts         会话与消息（模块级单例 + localStorage）
  stores/runtime.ts      /readyz + /api/config 共享快照
  utils/format.ts        statusTone / fmtTime / relTime / fmtNum / stepChainSummary / textOf
  utils/markdown.ts      marked + DOMPurify → `.md-body` 用 HTML
  utils/jsonCheck.ts     JSON 语法 + 顶层必填字段校验（行列定位，Agent 契约页用）
  data/agent-contracts.ts 12 个阶段模式的 input/output 模拟契约（真实接口未接）
  data/workflow.ts       DAG 数据模型 + 节点几何常量 + 分支算子 + 初始模板（编排页用）
  utils/dag.ts           环检测/可达性/拓扑序/分层布局（纯函数，编排画布用）
  components/workflow/FlowNode.vue  画布节点卡（头像/模式/分支端口，几何须与 data/workflow.ts 一致）
  router.ts              路由与信息架构
```

分层规则：

1. **全局样式只有 `tokens.css` 一处**。页面里只允许 `<style scoped>`；**禁止**再写非 scoped 的 `body/h2/.muted` 之类（旧模板遗留，已随页面删除，不许回来）。
2. 页面不得直接写颜色/字号字面量，一律 `var(--token)`。需要新令牌 = 加到 `tokens.css`，不要在页面里私自定义量族。字号阶梯同样只读令牌；当前档位（2026-11-30 改档，理由见 `tokens.css` §2.3 注释与设计文档 §2.3）：page 26 / block 18 / section 16 / row 16 / body 14 / secondary 14 / aux 13 / min 12 / brand 20 / badge 9，`body` 与 `secondary` 同号是刻意的——正文与说明文字靠颜色分层而不是字号。
3. 每个 SFC 必须**显式 import** 用到的组件（本项目没装 unplugin 自动导入）。
4. 共享小组件先进 `components/ui/`；只在单页用的小块留在页面内（scoped）。

---

## 3. 信息架构（已定，改动需先改 REDESIGN-PLAN.md）

| 路由 | 名称 | 页面型 | 备注 |
| --- | --- | --- | --- |
| `/` | 助手 | **A 型（680 列 + Composer）** | **永远预留给聊天**，其他功能不许占用 |
| `/dashboard` | 工作台 | B 型（1336 列） | |
| `/tasks` | 任务 | B 型 | Case 分诊台账 |
| `/cases/:id` | Case 详情 | A 型 | 非导航项，从列表进入 |
| `/plans` | 计划 | B 型 | Workflow 注册表 + 已封存计划 |
| `/scans` | 巡检 | B 型 | 触发扫描 + 扫描台账 |
| `/reports` | 日报 | A 型 | `GET /api/daily-report` |
| `/ops` | 运行状态 | B 型 | Stage/DLQ/计数器/注入演练 |
| `/workflows` | Workflow 编排 | 三栏画布（palette / DAG / 属性） | 拖 12 个 agent 组 DAG，节点分支取输出参数；草稿存本机，接口清单见 `docs/workflow-api.md` |
| `/agents` | Agent 设置 | 原生式设置卡 | 12 个模式 × 输入/输出 JSON 契约；模拟数据 + 前端校验，接口清单见 `docs/agent-contracts-api.md` |
| `/settings` | 设置 | B 型 | 侧栏贴底，不进主导航分组 |
| `/overview` `/health` | — | — | 旧路由 302 → `/dashboard` `/ops`，保留书签 |

- A 型 = 窄列 680 的长文/会话页；B 型 = 宽列 1336 的功能页。页面型由 `<PageLayout type="A|B">` 决定，**不许在页面里自己实现列宽与滚动**。
- 唯一滚动容器：A/B 型的 `.page-scroll`（`PageLayout` 内部）。侧栏里唯一滚动容器是会话树区。`AppShell` 的 `main` 禁止滚动。

---

## 4. 视觉硬规则（来自设计规范，违反即返工）

1. 白底 + 1px 描边；**无卡片填充、禁止彩色阴影与渐变**。阴影只允许两类：
   - 焦点环 `var(--focus-ring)` = `0 0 0 3px rgba(65,118,230,.15)`——全站唯一带颜色的阴影；
   - 中性灰抬升四档（§2.7 改档 2026-11-30）：`--elev-card`（大容器卡）/ `--elev-float`（画布悬浮面板）/ `--elev-raised`（小控件、画布节点基础）/ `--elev-selected`（节点选中）。
   页面里**不得再写 `rgba()` 阴影字面量**；需要新档位先加到 `tokens.css`。描边可用 `box-shadow: inset 0 0 0 1px var(--border)` 代替 `border`，当 `border` 会推动内容位移、破坏与几何常量对齐时优先用它（如 FlowNode 与连线端点）。
2. 三档灰不可混用：`--text`（正文/标题）、`--text-secondary`（副标题/次要）、`--text-muted`（辅助）。`--text-faint` **只用于占位/禁用，不得承载信息**。
3. **每页最多 1 个黑色 Primary**（`class="btn-primary"`）。其余动作用 `btn-secondary` / `btn-icon` / `btn-round`。
4. 强调色（`--accent`）只出现在两类位置：**当前 Tab** 与 **可操作控件**（发送钮、开关打开态、焦点环）。导航当前项只转近黑，不加蓝、不加填充。
5. **状态点**（饱和 8px 圆点 + 文字，`StatusTag`）与 **标签**（浅底胶囊，`.pill`）是两套视觉语言，**不可互换**。
6. `IconTile` 是页面里唯一多色位置，语义色只通过 `tone` 作用于 tile 本身。
7. 禁止渐变、彩色底块、硬编码 hex；描边只用 `--border`（输入框例外 `--border-field`）。
8. 间距基数 4。关键节距：列表行 68 + 行间 26；区块间距 48/40；`SectionHeader` 上 48 下 30。
9. 断点（§6.2）：≥1440 轨 72 / 列 1336·680；1280–1439 轨 72 / 列 `min(1336, 100%-128)`；1024–1279 轨 56；768–1023 列 `100%-128`；<768 轨 48 / 列 `100%-32`。侧栏 ≥1024 默认展开 390、可手动折叠；**<1024 强制折叠并隐藏展开按钮**。
10. 动效只有 120/150/180/200ms 四档（`--t-hover/--t-field/--t-tab/--t-expand`），且 `prefers-reduced-motion` 下归零。
11. 本期只落地**浅色**。深色主题是第二期：只允许覆盖 CSS 变量，不许给组件加分支。
12. 键盘焦点必须可见：全局 `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px }`，**禁止 `outline: none`**（输入框只把 offset 收 0 并加 `border-color: var(--accent)`）。
    - 唯一例外：**复合输入区**（如 Composer）——外层 `:focus-within` 给出 accent 描边 + 焦点环，内层 `textarea` 才允许 `outline: none`，前提是焦点指示由外层等效给出。新增这种写法必须写注释说明。
13. 颜色一律走令牌。黑底前景用 `--text-inverse`（不要在组件里写 `#fff`）；`theme.ts` 与 `tokens.css` 是唯一允许出现 hex 的两个文件，且两边必须同源。

---

## 5. 组件契约与禁用清单

| 要做的东西 | 用什么 | 禁止用什么 |
| --- | --- | --- |
| 列表 | `<div class="list">` + `ListItem`（`to`/`href`/`interactive`，插槽 `#badge` `#control`） | **NDataTable**（已明确弃用，全部改 ListItem 行）、手写 `<table>`（B 型页） |
| 表格式数据 | 仅 A 型正文允许 `.spec-table` | B 型页用 `.kv` 或 ListItem |
| 键值信息 | `.kv` / `.kv-row` / `.k` / `.v` | NDescriptions、栅格卡片 |
| 折叠块 | `details.fold` + `summary` + `.fold-body` | NCollapse |
| 状态 | `StatusTag`（点 + 文字） | NTag、自造彩色徽章 |
| 开关 | `SpecSwitch`（`role="switch"` + `aria-checked`） | NSwitch |
| Tab | `TabsBar`（`role="tablist"` / `role="tab"` / `aria-selected`） | NTabs |
| 指标 | `StatRow`（数字 20/700 `tnum` + 标签 12 灰） | NStatistic、指标卡片 |
| 空态 | `EmptyState`（可放一个 `btn-secondary`） | NEmpty、插画 |
| 骨架 | `.skeleton`（1.2s 呼吸） | 加载 spinner |
| 提示 | `useMessage()` / `useDialog()` | 自造 toast |
| 图标 | `Icon`（名字取自 `components/icons.ts`） | 任何图标库、emoji |

无障碍底线：纯图标控件必须 `aria-label`；chip 用 `aria-pressed`；导航当前项 `aria-current="page"`；侧栏折叠按钮 `aria-expanded` + `aria-controls="sidenav"`。

---

## 6. TypeScript / 代码规则

- `tsconfig.app.json`：`strict`、`noUnusedLocals`、`noUnusedParameters`、`verbatimModuleSyntax`（类型必须 `import type`）、`noEmit`。**不许放宽这些开关。**
- 模板里不要写带转义引号的长对象字面量——放到 `<script setup>` 里定义（vue-tsc 会报错）。
- **模板属性里嵌模板字符串时，内层字符串只能用单引号**：`:desc="\`${a ?? '-'} · ${b}\`"`。写 `"` 会提前闭合 HTML 属性，`vue-tsc -b` 报 `TS1003 / TS1005`，而 `npm run typecheck`（`--noEmit`）可能悄悄放过。同理模板里复杂表达式优先挪进 script。
- `vue-tsc --noEmit` 与 `vue-tsc -b` 检查范围不同：**提交前以 `npm run build` 为准**（它做全量语法 + 类型检查，才会抓到 `async function*` 写在对象字面量里这类错误）。
- `vue-tsc` **不会**检查模板里不存在的变量/绑定：模板用到的名字必须在 script 里真实声明（`computed` 也要 import）。
- 数据加载模式：`onMounted` + `try/catch` + `useMessage().error(e.message)`；失败保留上一次数据，页面不许白屏。
- 自动刷新模式：`SpecSwitch` 控制开关 + `setInterval`；`document.hidden` 时跳过；`onBeforeUnmount` 必须 `clearInterval`。
- `api/types.ts` 字段以 **orchestrator 实际响应**为准（见 §8 验证），不要凭想象增删字段。

---

## 7. 首页聊天＝已接线（不许越界）

1. 后端有 `POST /api/chat`（事件流）与 `GET /api/chat/health`，实现在 `orchestrator/.../chat_api.py`；
   它是**转发到助手服务**的通道，凭据只在服务端，前端拿不到也不该拿。
2. 缺省就是真后端（`httpAdapter`）。只有 `VITE_CHAT_BACKEND=mock` 才是本地演练——
   构建期开关只管"要不要演练"，运行时由 `probeAssistant()` 决定实际用哪个适配器
   （`dist` 是构建期产物，靠重新打镜像开关不现实）。**不许**在页面里直接 `fetch("/api/chat")`。
3. mock 不许伪装成真数据：状态行必须写明助手状态（已启用 / 未启用+原因 / 检测中），
   不许因为"还没探测出来"就显示成未启用，也不许静默假装有助手。
4. 会话状态只在 `stores/chat.ts`（模块级单例，`localStorage` 键 `iqe.chat.sessions.v1`，上限 50 条）；侧栏会话树和聊天页共享它。
5. 正文 Markdown 一律经 `utils/markdown.ts`（DOMPurify 净化）再 `v-html`；正文内部链接由聊天页拦截交给 `router.push`（避免整页刷新）。
6. 契约细节（事件形状、错误语义、后续 `/api/chat` 请求体）见 `docs/chat-contract.md`。

---

## 8. 后端接口地图与契约纪律

只读接口（页面随便用）：`/healthz` `/readyz` `/api/counters` `/api/config` `/api/stats` `/api/totals` `/api/scenarios` `/api/scans` `/api/cases` `/api/cases/{id}/detail` `/api/plans` `/api/workflows` `/api/dlq` `/api/daily-report` `/metrics` `/openapi.json`

**会写数据的接口只有 4 个**，调用前必须在 UI 上说得清、并二次确认：

| 接口 | 作用 | UI 要求 |
| --- | --- | --- |
| `POST /api/scan` | 触发一轮 Monitor 扫描（真的发命令） | 巡检页唯一主按钮，请求中 disabled |
| `POST /api/report/daily` | 生成某天日报 | 日报页 Secondary 按钮 |
| `POST /api/cases/{id}/replay` | 重放 Case | 必须 `useDialog()` 确认 |
| `POST /api/ops/inject` | 故障注入演练（真往总线发命令） | 必须在折叠块里、文案明确「会真的发命令」 |

契约纪律：

- **`GET /api/cases/{id}`（半聚合旧接口）已从前端删除**，Case 详情只用 `/api/cases/{id}/detail`。
- 改任何 `/api/*` 返回形状，先跑 `make ui-check`（`orchestrator/src/iqe_orchestrator/tools/api_contract_check.py` 断言的键必须与 `api/types.ts` 一致），再改前端。
- 前端契约要新增字段：`api/types.ts` 先加类型，页面再消费；不要 `as any`。
- 文档漂移要一起修：`deploy/deploy.sh` 里「根路径 404」的注释与 `web.py` 实际 302 行为不一致（已知待修）。

---

## 9. 验证配方（提交前必须全绿）

```bash
cd web-worktree/web-ui
npm run typecheck          # vue-tsc --noEmit（可并发跑，不写产物）
npm run build              # vue-tsc -b && vite build（提交前必须通过）
```

```bash
cd web-worktree            # 后端侧
# 关键：.venv 里的 editable 安装指向主 worktree（code/）。在 web-worktree 里测本分支
# 的后端必须显式指过来，否则测的是另一份代码：
export PYTHONPATH="$PWD/orchestrator/src:$PWD/agents/src"

make test                  # 单测 + 契约测（当前 62 passed）
PG_DSN=... make ui-check   # JSON 契约断言（含 --empty 边界），不许变红
make ui-hosting            # SPA 托管契约（不连 DB/broker）：根 302、深链回落、/api 不被接管
```

`secrets.env` 是 gitignored 的，**worktree 里没有**；取主 worktree 的：
`set -a && source ../code/deploy/secrets.env && set +a`（含 `PG_DSN` / `CI_APP_PASS`）。

起后端实测（本地联调，前端 :5173 代理或构建后由后端直接托管 `/ui/`）：

```bash
cd web-worktree
export PYTHONPATH="$PWD/orchestrator/src:$PWD/agents/src"
set -a && source ../code/deploy/secrets.env && set +a
AMQP_URL="amqp://ci_orch:$CI_APP_PASS@10.100.200.12/%2Fci_check" \
HTTP_PORT=8090 SCHEDULER_ENABLED=false LOG_JSON=false \
nohup ../.venv/bin/python -m iqe_orchestrator.main
```

注意：编排进程会**等 broker 才绑端口**；broker 拒连时端口不会出现，此时用
`make ui-hosting`（ASGI 直连）验托管、用 `make ui-check` 验 JSON 契约，不要因此以为没测。

**不许**为了让检查变绿而放宽 `make ui-check` 的断言或删测试。

---

## 10. 协作与流程约束（本项目的通用约束）

1. **先规划再执行**：结构性改动先出计划（`REDESIGN-PLAN.md`），得到确认后再动代码；实施中发现偏差先更新计划文件再继续。
2. **前端改动只在 web-worktree**：`/home/amd/sut-target-os/python_langraph_os_demo/web-worktree`（分支 `feature/jsd_web_ui`）。后端改动在 `feature/jsd_orchestrator_backend`；不要把前端半成品写进主 worktree。
3. **单并发**：委派子任务时同时最多 1 个子代理在跑（本机推理引擎并发有限）。需要并行时串行排队。
4. **AI 不得自行把工作项标记完成**：执行完调用 `workbench_request_completion` 提交验收申请，由用户验收；父任务通过才级联完成子任务。关键上下文/决策用 `workbench_save_task_memory` 存任务共享记忆。
5. **只写草稿的工具不要绕过用户确认**（任务提案、点子聚类、报告、知识条目）。
6. 文档同步是改动的一部分：`web-ui/README.md`、`docs/architecture/00_*`、`docs/architecture/05_*`、`deploy/deploy.sh` 里涉及 UI 的段落要一起改。
7. 提交粒度：一个阶段（P0/P1/…）一个 commit，`feat(web-ui): P2 组件层…` 这种可追溯的标题；`dist/`、`node_modules/`、`*.tsbuildinfo` 不入库（已在 `.gitignore`）。

---

## 11. 已知缺口 / 下一期

- 深色主题（第二期，仅覆盖 `tokens.css` 变量）。
- 无测试框架：`vitest`（组件单测）与 Playwright（视觉回归 / 断点截图）尚未接入，属下一阶段。
- 聊天后端已实现（`POST /api/chat` + `GET /api/chat/health`，见 `docs/api/README.md` §13）；`mockAdapter` 只保留给离线演示与 `VITE_CHAT_BACKEND=mock` 构建。
- `StepChain.vue` 已删除：步骤链改用 `stepChainSummary()` + `.kv` / `.spec-table`。
- 聊天「会话轨迹」Tab 读的是事件流里的 `trace` 帧（助手每调一次外部工具一帧），按轮次排成时间线。
- **两边后端暂时不一致**：主 worktree `code/` 有一批未提交的后端改动（`stage-contracts.json` 扩容、
  `common/contracts.py`、`app.py` ±4 行、新增 `docs/architecture/08_*` `09_*`、`tests/contract/test_modes_detail.py`、
  `tools/`、`scripts/dev_infra.sh`），尚未并入 `feature/jsd_web_ui`。合并前不要假设两个 worktree 的后端等价。
- broker（RabbitMQ `10.100.200.12`）当前对新连接返回 `Connection.Close`（`broker not ready`），
  因此 `make test-integration` 与手动起整进程会卡在等 broker；本期用 `make ui-check` + `make ui-hosting` 覆盖契约。
