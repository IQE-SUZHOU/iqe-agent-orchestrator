# iqe-web-ui —— 编排层 Web 前端（Vue 3 + Naive UI）

`python_langraph_os_demo/code` 的**第三个自包含子项目**：单页应用（SPA），取代原来编排层里的
Jinja 模板页面。它不依赖任何 Python 代码，运行时只调用编排层的 `/api/*` 接口。

* 框架：Vue 3（`<script setup>` + TypeScript strict）+ **Naive UI**（只用 `NConfigProvider` /
  `NMessageProvider` / `NDialogProvider`，其余视觉全部自建，浅色主题）
* 构建：Vite 5，`base: "/ui/"`，产物 `dist/` 由编排层挂载到 `/ui/*`
* 路由：`createWebHistory("/ui/")` —— 深链（如 `/ui/cases/<id>`）由后端回退到 index.html
* 视觉规范真源：`../架构设计/Web界面布局与色调规划-聊天页-功能页-侧栏.md`（浅色、描边优先；阴影只有焦点环与 §2.7 的四档中性灰抬升令牌）
* 施工真源：`REDESIGN-PLAN.md`（本目录）；改动前请先读 **`AGENTS.md`**（硬规则与禁用清单）

## 页面（信息架构）

| 路由（SPA 内） | 页面类型 | 页面 | 数据来源 |
|---|---|---|---|
| `/` | A 型（680 列 + 输入区） | **助手**：预留聊天页，纯前端 mock 适配器 | 无（契约见 `docs/chat-contract.md`） |
| `/dashboard` | B 型（1336 列） | 工作台：上半页**系统状态便签墙**（最新任务进展 / 需要注意 / Agent 状态 / 台账总量 / 处理速度 / 巡检调度，每张可跳转）+ 下半页分布明细 | `/api/totals` `/api/stats` `/api/scans` `/api/bigscreen/snapshot` `/api/tasks` `/api/inspections` |
| `/tasks` | B 型 | 任务：Case 台账 + 筛选 + 手动扫描 | `/api/cases` `/api/totals` `POST /api/scan` |
| `/plans` | B 型 | **暂时隐藏**（`src/featureFlags.ts` 里下线：侧栏入口去掉、路由回落 `/dashboard`；页面代码与接口调用原样保留，删登记即恢复）。计划：Workflow 注册表 + 已封存计划 + 模式权威 | `/api/workflows` `/api/plans` |
| `/scans` | B 型 | **巡检计划**：计划卡片（pipeline + 策略 + 下次执行 + 立即跑一轮）+ 新建/编辑表单（pipeline 从 Jenkins 读，策略五种）+ 执行台账 + 扫描台账 + 「一次性巡检」（明确标注走夹具 `mock-jenkins`） | `GET/POST /api/inspections` `PUT/DELETE /api/inspections/{id}` `POST /api/inspections/{id}/run` `/api/inspection-executions` `/api/jenkins/status` `/api/jenkins/pipelines` `POST /api/scan` `/api/scans`；契约见 `docs/inspection-api.md` |
| `/reports` | A 型 | 日报：按 Markdown 渲染正文 + 指标 / Case 列表 | `/api/daily-report` `POST /api/report/daily` |
| `/ops` | B 型 | 运行状态：Stage 执行、DLQ、探活、计数器、故障注入演练 | `/api/stats` `/api/dlq` `/api/counters` `/healthz` `/readyz` `POST /api/ops/inject` |
| `/cases/:id` | A 型 | Case 详情：概览 / 步骤 / 证据与结论 / 产物（一次请求取齐） | `/api/cases/{id}/detail` `/api/plans/{id}/yaml` `POST /api/cases/{id}/replay` |
| `/workflows` | 三栏画布（素材栏 / DAG / 属性） | Workflow 编排：拖 12 个阶段模式组 DAG，分支条件取各模式输出参数；草稿存本机 localStorage | `/api/workflows/modes` `GET/PUT /api/workflows/drafts/{key}`；发布/校验等缺口见 `docs/workflow-api.md` |
| `/agents` | 整页容器卡 | Agent 设置：12 个阶段模式的输入 / 输出 JSON 契约 + 前端校验 | `/api/agents/contracts` `PUT /api/agents/contracts/{mode_key}/{direction}` `POST /api/agents/contracts/validate`（后端没起时退回 `src/data/agent-contracts.ts` 本地样例） |
| `/debug` | B 型（agent 列表 + 编辑双栏） | **点我试试**：按 agent 选模式 → 按契约造模拟输入 → 投给单个 agent → 看回执 / DLQ 原因 | `/api/agents/contracts`；发送通道 `POST /api/dev/agents/{stage}/send` **后端未实现**（页面按 404 显示「接口未接入」并给请求预览 + curl），契约见 `docs/debug-send-api.md` |
| `/bus` | B 型（agent 队列列表 + 编辑双栏 + 跨两列拓扑） | **Event Bus**：每个 agent 对接消息队列的队列 / 绑定键 / 并发度 / 队列 TTL / 死信 / 账号，可编辑并本机校验 | 读 `GET /api/bus/topology`、写 `PUT /api/bus/agents/{stage}` **后端均未实现**（404 时退回 `src/data/bus-topology.ts` 本机镜像并标注来源），契约见 `docs/event-bus-api.md` |
| `/settings` | B 型（贴底） | 设置：只读配置快照、界面偏好、接口直链 | `/api/config` `/readyz` |

旧路径 `/overview` `/health` 保留重定向到新页；未匹配路径进 404 页。

### 大屏（不在上面这 13 页里）

`web-ui/` 里**没有大屏实现**：原来那份无依赖 canvas 子应用 `web-ui/bigscreen/`（独立 URL `/bigscreen/`、独立构建 `dist-bigscreen/`）
已于 2026-12-01 移除，`web-ui/` 只留接口契约 [docs/bigscreen-api.md](docs/bigscreen-api.md)。
现役大屏在仓库根目录：[../bigscreen3d/](../bigscreen3d/)（Three.js 场景 + 独立模拟引擎 + 纯静态托管，**本分支上它挂在 IQE 同源子路径 `/bigscreen3d/`**，
分支 `feature/jsd_bigscreen_3d` / `feature/jsd_web_ui_3d`），它复用同一份 WS 协议与 `/api/bus/queues` 契约
（它自己的 `bigscreen3d/docs/backend-api.md` 明确写了复用关系）。两个实时接口**后端仍未实现**（实测 404 / 握手失败），
所以大屏上的「等待处理数据量」与「逐条流转」目前只能是演示值或「未接入」。

**只有一个前端服务，默认入口永远是 IQE。**大屏挂在**同源子路径 `/bigscreen3d/`** 上，不是另一台服务器：

| 场景 | IQE | 大屏 |
| --- | --- | --- |
| dev（`npm run dev`，:5173） | `http://127.0.0.1:5173/` → 302 → `/ui/` | `http://127.0.0.1:5173/bigscreen3d/` |
| `npm run preview`（:4173） | 同上 | 同上（`vite.config.ts` 里 `serveBigscreen()` 同时挂了 dev 与 preview） |
| 生产（orchestrator :8080） | `/` → 302 → `/ui/` | `/bigscreen3d/`（`web.py::mount_bigscreen3d`，目录找不到就不挂，IQE 不受影响） |

**dev 的 `/ws` 已代理到后端**（`vite.config.ts` 里 `PROXY` 带 `ws: true`，dev 与 preview 共用同一份）：
前端可以连同源 `ws://127.0.0.1:5173/ws/bigscreen`，不必硬编码 `:8080`。实测（2026-12-01）经代理订阅后 10 秒收到
`snapshot 1 / subscribed 1 / agent_metrics 5 / node_status 5 / ping 1`。换后端地址：`BACKEND_ORIGIN=http://127.0.0.1:8081 npm run dev`。

**大屏吃的是真数据**（`bigscreen3d/js/live.js`）：同源轮询 `GET /api/bigscreen/snapshot` + `GET /api/workflows/modes`，加 `WS /ws/bigscreen`（订阅 `flow / agent_metrics / node_status / dlq`）。
顶栏徽章只有四种说法，且说的就是屏上数字的来源：**实时接口**（帧新鲜）／**本机镜像**（接口断了，显示最后一次真值并写明「多少秒前」）／**接口异常**（读不到，不补 0）／**演示模拟**（后端没接上，`sim.js` 在驱动）。
实时模式下「注入案件」「毒消息」「注入率」「场景」四个入口是灰的——大屏不往真环境里造案件，要注入请走 IQE 调试页或后端 `POST /api/ops/inject`。离线自测：`make bs3d-live`。

入口只有一处：**设置页左侧分区里，「接口入口」下面多了一个同级项「大屏」**（`src/pages/SettingsPage.vue`），
点击在**新标签**打开 `/bigscreen3d/`，不离开 SPA、不切换分区；SPA 其它页面与侧栏都没有大屏入口，
根路径 `/` 也不会落到大屏。要指向别处用 `VITE_BIGSCREEN_URL` 覆盖（构建期变量，改了要重新 `npm run build`）。
之前那个把大屏放在根路径的独立静态服务（`:8092`）已经停掉——两套前端服务会让人以为有两个入口，别再用。

## 开发与构建

```bash
npm install                # 或仓库根：make web-ui（install + build）
npm run dev                # http://127.0.0.1:5173/ui/ —— 代理 /api /healthz /readyz /metrics → 127.0.0.1:8080
npm run build              # vue-tsc -b 类型检查 + vite build → dist/
npm run typecheck          # 只跑 vue-tsc --noEmit

npm run preview            # 预览 dist

```

开发时后端不必构建前端：`vite.config.ts` 已把 `/api/*` 等代理到本机编排层（默认 `8080`）。

## 与后端的契约（托管方式）

* 编排层 `web.py::mount_web_ui(app)` 把构建产物挂到 `/ui/*`（**必须最后注册**，不劫持 API）：
  dist 查找顺序 `IQE_WEB_DIST` → `<cwd>/web-ui/dist` → 包内 `web_dist/`（镜像路径）。
* 未命中的 `/ui/<深链>` 回退 index.html；`api` `healthz` `readyz` `metrics` `docs` 等服务器前缀
  直接 404，不被 SPA 接管。根路径 `/` 只做 302 → `/ui/`（书签与部署提示都写在根上）。
* dist 缺失时 `/ui/*` 不挂载，编排层只警告不报错 —— 本地先 `make web-ui`。
* 契约回归：`PG_DSN=... make ui-check`（`iqe_orchestrator.tools.api_contract_check`）断言
  `/api/*` 响应形状与 `src/api/types.ts` 一致；SPA 托管行为由 `tests/integration/test_e2e_monitor_scenarios.py` 覆盖。

## 目录

```text
web-ui/
├── AGENTS.md                       # 架构与规则（改代码前先读）
├── REDESIGN-PLAN.md                # 本次重排的实施计划与决策表
├── docs/chat-contract.md           # 聊天后端接线契约（ChatAdapter / SSE / 验收清单）
├── docs/bigscreen-api.md           # 大屏接口契约（两份大屏实现共用；canvas 版实现已移除）
├── index.html                      # <div id="app">
├── vite.config.ts                  # base=/ui/、@ → src、dev proxy → :8080
├── tsconfig{,.app,.node}.json      # strict + noUnusedLocals；vue-tsc
└── src/
    ├── main.ts  router.ts  App.vue
    ├── theme.ts                    # Naive 覆盖（与 tokens.css 同源 hex）
    ├── styles/tokens.css           # L0 设计令牌 + 全局类（唯一全局样式层）
    ├── api/{client.ts types.ts chat.ts}
    ├── stores/{chat.ts runtime.ts} # 模块级单例（无 pinia）
    ├── utils/{format.ts markdown.ts}
    ├── components/                 # AppShell / SideNav（双层侧栏）/ ui/*（PageLayout PageHeader
    │                               #   SectionHeader ListItem IconTile StatusTag TabsBar
    │                               #   StatRow SpecSwitch EmptyState Icon）
    └── pages/                      # Chat Dashboard Tasks Plans Scans Reports Ops CaseDetail
                                    #   WorkflowPage AgentSettings Debug Bus Settings NotFound
```

## 新增一个接口的用法

1. `src/api/types.ts` 加响应类型（先核对后端实现，不要照抄旧字段名）；
2. `src/api/client.ts` 加方法（统一走 `request<T>()`，404 等错误抛 `ApiError`）；
3. 页面里 `await api.xxx()` 调用；后端聚合接口的形状变化先跑 `make ui-check` 暴露。

## 聊天（本期预留）

首页聊天走真后端：`src/api/chat.ts` 定义 `ChatAdapter` 接口，缺省是 `httpAdapter`（`POST /api/chat` 事件流，
后端由编排层转发给助手服务），页面挂载时探一次 `GET /api/chat/health` 决定用哪个适配器。`mockAdapter` 走本地演练并在
首行声明「未接入模型与后端」。接真实后端时按 `docs/chat-contract.md` 实现 SSE 端点
`POST /api/chat`，用 `VITE_CHAT_BACKEND=mock` 才切到演练适配器，页面代码不改。
