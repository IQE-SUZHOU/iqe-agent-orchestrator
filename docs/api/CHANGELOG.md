# 接口变更历史 — Orchestrator API

> 前端只读这个文件即可。标记含义见 [README.md §0](README.md#0-变更标记规范前端只需看这个)。
> **当前 API_VERSION：`v1.0.0`**（与 [README.md](README.md) 顶部、`openapi.snapshot.json` 的 `x_api_version` 必须一致）。

标记：🆕 ADDED · ♻️ COMPAT · ⚠️ BREAKING · 🗑️ DEPRECATED · ❌ REMOVED · 📝 DOCS

---

## 未发布（合并 `jsd_web_ui_3d`：巡检 + 消息总线 + 大屏）— 目标 `v1.2.0`

> **全是新增端点**，一个既有字段都没动、一个既有参数都没改。合并进来的前端（`/ui/inspections`、`/ui/bus`、`/ui/debug`、`/bigscreen3d`）
> 等的就是这批接口；正文与实测响应见 [README.md §10](README.md#10-巡检计划与-jenkinsv120) / [§11](README.md#11-消息总线调试投递与大屏v120)。
> 下面的示例都来自本地实跑（PG + RabbitMQ 27 队列 + 12 个 agent 进程 + 真 Jenkins `172.31.0.3:30080`，45 条 pipeline）。

### 🆕 ADDED

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A11 | `GET /api/inspections` | 巡检计划列表 + `strategies` + `inspection_tick_s` + `scheduler_enabled` | `client.ts:65` → InspectionsPage |
| A12 | `POST /api/inspections` | 建计划，成功 **201** | `client.ts:67` → InspectionsPage |
| A13 | `PUT /api/inspections/{plan_id}` | 改计划 / 启停（只改传上来的字段；改了策略会重新排期） | `client.ts:69` → InspectionsPage |
| A14 | `DELETE /api/inspections/{plan_id}` | 删计划（历史 case 与执行台账保留） | `client.ts:74` → InspectionsPage |
| A15 | `POST /api/inspections/{plan_id}/run` | 人工立刻跑一轮，`?wait=true` 等案件跑完；**不挪** `next_run_at` | `client.ts:78` → InspectionsPage |
| A16 | `GET /api/inspections/{plan_id}/execs` | 某计划的执行台账 | `client.ts:83` → InspectionsPage |
| A17 | `GET /api/inspection-executions` | 跨计划的执行台账（页面下方"最近执行"） | `client.ts:86` → InspectionsPage |
| A18 | `GET /api/jenkins/status` | Jenkins 配了没 / 连得上没（`configured` / `reachable` / `jobs`） | `client.ts:87` → InspectionsPage、SettingsPage |
| A19 | `GET /api/jenkins/pipelines` | 建计划时选的 pipeline（**失败也 200**，按 `ok` 分支） | `client.ts:89` → InspectionsPage |
| A20 | `POST /api/dev/agents/{stage}/send` | 「点我试试」：投一条调用方指定的数据并把产出读回来 | `client.ts:167` → DebugPage |
| A21 | `GET /api/bus/topology` | 交换机 + 12 条 mode 边界 + 共享队列现值 | `client.ts:176` → BusPage |
| A22 | `PUT /api/bus/agents/{key}` | 下发一条边界的队列配置（`?dry_run=true` / `?recreate=true`） | `client.ts:184` → BusPage |
| A23 | `GET /api/bus/queues` | broker 队列堆积现值（`?prefix=q.agent.`） | — 排障 / 大屏 |
| A24 | `GET /api/bus/queues/{queue}/peek` | 队列里最近几条命令（**编排层内存摘要**，`source:"orchestrator-memory"`） | — 大屏"收件室" |
| A25 | `GET /api/bus/changes` | 总线配置变更审计流水 | — 审计 / 排障 |
| A26 | `GET /api/bigscreen/snapshot` | 大屏一帧全量（与 `WS /ws/bigscreen` 的 `snapshot` 帧同字段） | — `bigscreen3d/js/live.js` |

**前端只需要记住的四件事**：

1. **计划类接口全部 201 / 200，错误看 `detail`**：422 的 `detail` 是一句中文（不是 FastAPI 的 `loc/msg/type` 数组），可以直接显示。
   每种策略只认自己那几个 `params` 键，给 `once` 传 `cron` 会被挡下来而不是静默忽略。
2. **`POST …/run` 与 `/api/jenkins/pipelines` 失败也返回 200**：前者判 `body.status`（`done` / `blocked` + `error.code ∈ jenkins_*`），
   后者判 `body.ok`。巡检拿不到 Jenkins 时**不会**拿夹具冒充，会把原因原样带回来。
3. **`PUT /api/bus/agents/{key}` 能改的只有 4 个字段**（`prefetch` / `message_ttl_ms` / `dlq_exchange` / `dlq_binding_key`）：
   队列名、交换机、绑定键、账号是跨团队合同，改成别的值直接 422；改了后三个还要 `?recreate=true` 才生效
   （否则 `applied:"pending_recreate"`，页面上要写清"尚未生效"）。`applied` 六取值见 README §11。
4. **`peek` 与 `topology` 的数据源要显示出来**：`peek` 只有编排层自己发出去的消息、进程重启即清空；
   `topology` 的 `source` 字符串说明这次读的是 broker 实时值还是仓库默认配置。

### 📝 DOCS（同批）

- 接口审计工具 `tools/api_doc_audit.py` 现在会连 `bus_api.py`（`APIRouter(prefix="/api/bus")`）与 `bigscreen.py` 上的路由一起扫，
  并把 `${wait ? "?wait=true" : ""}` 这类**拼查询串的三元**归一化成 query，不再造成 `/api/…/{}` 幽灵端点。
- README §2 索引表 30 → 46 行，`client.ts` 行号全部按当前文件重标（审计会核对，UI-LINE）。
- `/bigscreen3d` 属页面入口（302 + 静态挂载，`include_in_schema=False`），与 `/`、`/ui/*` 一样不进索引表，写在 README §7。

---

## 未发布（编排节点配置世代，doc 09 P4）— 目标 `v1.1.0`

> 与 P5 的 `/api/admin/*` 一并定版；下面 3 条**只加字段、不动既有字段**，前端现在就能读。
> 背景：编排节点的语义从代码搬进了 JSON（P3），生效版本存在 PG `config_revisions`（P4）。

### ♻️ COMPAT

| # | 端点 | 变更 | 前端动作 |
|---|---|---|---|
| C1 | `GET /readyz` | 200 响应新增 `nodes_version`（生效的节点配置世代，形如 `2026-11-27.4`）与 `degraded_config`（`true` = PG 里的版本没读上来，正在跑镜像内基线） | 健康页可展示"配置世代"；`degraded_config=true` 要显式告警，**别当 ready 的正常态** |
| C2 | `GET /api/config` | 新增 `nodes` 对象：`nodes_version` / `nodes_sha`（前 12 位）/ `nodes_origin` / `degraded_config` / `nodes_history[]`（本进程换过的世代，新 → 旧） | 只读展示即可；编辑入口等 P5，不要自己拼 PUT |
| C3 | `GET /api/cases/{id}/detail` | `progress` 新增 `nodes_version`：这条 case **开跑时**钉住的配置世代（在飞期间发布新配置不会变） | 详情页可显示；**老 case 没有这个键**，按缺省处理（呼应 §9「progress 键集随运行状态变化」） |

---

### 🆕 ADDED

前端 `/ui/agents`（Agent 契约设置）与 `/ui/workflows`（编排画布）从"纯前端模拟数据"改为真调后端。

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A5 | `GET /api/agents/contracts` | 12 个 agent 的默认输入/输出字段 + demos 样例 + 已定制内容 | `client.ts:117` → AgentSettingsPage |
| A6 | `PUT /api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向契约（字段级 422 校验） | `client.ts:125` → AgentSettingsPage |
| A7 | `POST /api/agents/contracts/validate` | 只校验不落库，口径与 PUT 一致 | `client.ts:133` → AgentSettingsPage |
| A8 | `GET /api/workflows/modes` | 画布 palette（12 mode 输出端口 + 建议分支）+ 内置默认流程 | `client.ts:139` → WorkflowPage |
| A9 | `GET /api/workflows/drafts/{key}` | 读编排草稿（`default` 是内置只读流程） | `client.ts:142` → WorkflowPage |
| A10 | `PUT /api/workflows/drafts/{key}` | 保存编排草稿（服务端复核环/引用/分支） | `client.ts:145` → WorkflowPage |

**字段来源（不是手写）**：字段名/类型/必填/枚举取 `stage-contracts.json`（与执行期 `_check_output` 同口径），
输入字段来源取 `nodes.json` 的 `input.fields`，编号与职责取 `AGENTS_CATALOG`。
**存储复用** `config_revisions`：`kind=agent_contracts`（单世代 published，行锁合并）/ `kind=workflow_drafts`（多档并存）。
**没连 PG 时**：GET 照常返回默认值 + `storage:"none"`；PUT 在字段校验通过后才 503，页面可降级只读。

**前端要改的一处**（已在本次前端提交内完成）：mode 键从自造别名改为后端真名——
`triage.route→triage.classify`、`remediation.propose→remediation.fix`、`ticketing.file→ticketing.create`、`reporting.daily→reporting.case`（`reporting.daily` 仍是日报模式的真实键，只是不属于这 12 个 agent）。

### 🔧 FIXED（2026-11-30 全接口联调）

对着真后端（PG + RabbitMQ + 8 个 Agent）把前端 26 个调用逐个打过一遍，修掉的都是**文档与前端**的问题，接口本身没有改动：

| # | 对象 | 现象 | 处理 |
|---|---|---|---|
| F1 | README 索引表 UI 列 | **14 行行号漂移**（如 `/api/config` 标 `client.ts:39`，那里是 `q()` 辅助函数）；`/api/ops/inject`、`/api/daily-report` 在用却标「—」；`/api/cases/{id}` 标了「前端在用」，但前端只调 `/detail`（4 段详情早已被 11 段 detail 取代） | 按当前 `client.ts` 重新生成行号；两处补 ✅；`/api/cases/{id}` 改标「前端未用」，正文同步说明留给排障脚本 |
| F2 | `tools/api_doc_audit.py` | 只发现「标了在用但搜不到」，发现不了「行号指到别的接口」和「标了未用却在调」 | 新增 `UI-LINE`（行号必须落在调用本端点的那一行 ±1）与 `UI-MARK`（标 — 却在调）两类检查；`/api/chat` 进 `PLANNED_CALLS`（契约已定、后端未实现，前端默认 mock）、`/metrics` 进 `LINK_ONLY`（只作地址速查外链） |
| F3 | `web-ui/src/api/client.ts` | `workflowDraft()` 默认 key 是 `default` —— 那是内置只读流程，照着默认值 PUT 必 403 | 默认改 `draft`，与画布、后端可写草稿键一致 |
| F4 | `web-ui/src/pages/OpsPage.vue` | `bad_command` 若复用已被消费过的幂等键，消息在 Agent 的 claim/`has_result` 层就 ack 了，走不到契约校验，**不进 DLQ**，页面仍报「注入完成」 | 改为 warning：提示换 `case_id` / `step_id` / `attempt` 再试；种类说明补「幂等键必须没被消费过」 |

> 联调口径：`/api/workflows/drafts/draft` 首次 GET 404 属正常（还没存过草稿），前端落回内置流程；`/api/daily-report` 404 = 该日无日报，页面显示「没有日报」而不是报错。

---

## v1.0.0 — 2026-11-27（当前基线，代码 `f0004df`，线上 `e429b0f7`）

**这是接口文档首次成文。** 自本条起，24 个端点被冻结为基线，任何改动都必须在此追加条目。

### ⚠️ BREAKING（本版本引入，来自提交 `f0004df` Web 前端重构）

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | ❌ `GET /` 不再是服务端 HTML 页面 | 原来是 `HTMLResponse` 首页；现在 **302 → `/ui/`**，且 `include_in_schema=False`，**不再出现在 `/openapi.json`** | 不要用 `fetch("/")` 解析 HTML。要拿数据用 `/api/totals` |
| B2 | ❌ `GET /ui/cases/{case_id}` 不再返回服务端渲染 HTML | URL 保留但由 SPA 回落到 `index.html`（对无 JS 客户端 / 抓取器是破坏的） | 直接跳 `#/` 外的 SPA 路由即可；需要数据用 `/api/cases/{id}/detail` |
| B3 | ❌ `GET /ui/plans`、`GET /ui/health` 同上 | 服务端渲染页被删，改由 SPA 接管同名路径 | 同上 |
| B4 | ⚠️ Jinja 模板层整体下线 | `app.py` 不再 import `Jinja2Templates` | 任何依赖 HTML 页面的脚本/测试都要改用 `/api/*` |

### 🆕 ADDED（本版本引入，来自 `f0004df`）

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A1 | `GET /api/cases/{id}/detail` | 详情页 11 段一次取齐（替代服务端拼装） | `client.ts:73` → CaseDetailPage |
| A2 | `GET /api/totals` | 首页 5 个 KPI | `client.ts:53` → OverviewPage |
| A3 | `GET /api/counters` | 指标文本走 `/api` 前缀 | `client.ts:50` → HealthPage |
| A4 | `GET /api/config` | 4 个开关快照 | `AppShell.vue:39`（**裸 fetch，未走 client.ts**） |

### 📝 DOCS

- 首次成文：24 个端点的字段表、错误码、实抓响应样例。
- 记录了 8 条"前端需防御的契约现实"（README §9），其中 4 条是本次通读代码时新发现的隐性差异：
  `progress` 键集随运行状态变化、列表与详情的字段集不同、`evidence` 只有 400 字 `excerpt`、`limit=-1` 直接 500。
- 新增审计工具 `tools/api_doc_audit.py` + `make api-audit` / `api-audit-live` / `api-audit-update`，
  以本文件与 `openapi.snapshot.json` 为基线做四方比对（代码 / 文档 / `web-ui/src` / 线上 OpenAPI）。
  **前端动作：把 `make api-audit` 当接口变更门禁**——它退出 1，说明有人改了接口却没在这里登记。
- 已知边界：后端未写 `response_model`，**响应字段变动工具扫不到**，仍须人工在本文件标注。

---

## v0 — 2026-11-27 之前（未成文，仅追溯 3 条）

> 接口文档此前不存在，**更早的变更没有完整记录**。下面是从 git 里能确证的、对前端有影响的节点，仅作背景，不作为契约依据。

| 提交 | 影响 | 追溯标记 |
|---|---|---|
| `619386c` refactor: 8 Agent / 13 mode 新模型 | `mode_rules` 从 6 stage 扩到 8 stage × 13 mode；`/api/workflows` 的 `mode_rules` 内容变化 | ⚠️ 消费 `mode_rules` 的代码要按 13 mode 遍历 |
| `619386c` 同上 | Case `status` 词表扩到 16 个 | ♻️ 前端状态映射表需补齐（未知状态要有兜底显示） |
| `b41bf24` refactor: 拆分为 orchestrator / agents 两个自包含子项目 | `GET /api/cases/{id}/plan.yaml` 引入（此前无计划原文下载） | 🆕 |

---

## 待发布（未合入代码，前端先别动）

| 计划项 | 预期标记 | 影响 |
|---|---|---|
| `/api/admin/nodes` 一族（节点定义编辑/校验/发布/回滚），来自 [09 方案](../architecture/09-编排层节点元数据化与热更新方案.md) P5 | 🆕 ADDED（新增端点） + ⚠️ BREAKING（**全部写接口加 `IQE_ADMIN_TOKEN` 鉴权**） | 现有 `POST /api/scan`、`/api/ops/inject` 是否一并纳入鉴权，P5 定稿时在本表更新 |
| `/api/workflows` 的 `mode_rules` 读取源从 Python 常量改为 `stage-contracts.json` | ♻️ COMPAT | 字段与结构不变 |
| `GET /api/config` 收编进 `client.ts` | ♻️ COMPAT（前端侧） | 后端不变，审计工具的 `UI-CALL` 检查会少一条豁免 |

---

## 追加条目的模板

```markdown
## vX.Y.Z — YYYY-MM-DD（代码 <sha>，线上 <sha>）

### ⚠️ BREAKING
| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | `GET /api/xxx` 删除字段 `foo` | 该字段自本版本起不再返回 | `types.ts` 删 `foo`；`CaseDetailPage.vue` 的显示改为 … |

### 🆕 ADDED
…

### ♻️ COMPAT / 🗑️ DEPRECATED / 📝 DOCS
…
```

**版本递增**：有 BREAKING → MAJOR；有 ADDED → MINOR；只有 DOCS → PATCH。三处版本号（README 顶、本文件顶、`openapi.snapshot.json` 的 `x_api_version`）必须同步，`make api-audit` 会检查一致性。
