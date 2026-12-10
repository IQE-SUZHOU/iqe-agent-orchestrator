# 北向 HTTP 接口文档 — Orchestrator API

> **API_VERSION：`v1.0.0`（2026-11-27）** · 代码基线 `f0004df` · 线上基线 `e429b0f7`
> 前端对接的唯一入口文档。**改接口必须同步改这里**，规则见 [§8 变更流程](#8-变更流程)。
> 变更历史单独看 [CHANGELOG.md](CHANGELOG.md)。
>
> **本版本前端待办**：4 条 ⚠️ BREAKING（B1–B4，`f0004df` Web 重构遗留，都是「服务端页面改 SPA」)，
> 其余端点与重构前一致。之后每次改动都会在本行更新。
>
> **未发布批次（目标 `v1.2.0`，合并 `jsd_web_ui_3d` 之后重抓）**：巡检计划 CRUD + 手动触发（§10）、
> Jenkins 只读探活（§10）、消息总线路由与堆积只读/改写（§11）、大屏快照（§11）、`/bigscreen3d` 页面（§7）。
> 这批**全是新增**，不动任何既有字段；`/api/bus/*` 与大屏的写路径没有 HTTP 接口。

本文所有响应示例都是**从线上实抓**（`http://172.31.1.15:30099`），不是手写虚构。

---

## 0. 变更标记规范（前端只需看这个）

每个接口标题下有一行标记，形如：

```
`since v1.0.0` · 前端在用：api/client.ts:66 → OverviewPage.vue
```

| 标记 | 含义 | 前端要不要动 |
|---|---|---|
| 🆕 **ADDED** | 新增接口，或已有接口新增**可选**字段 | 不用动，可用新的 |
| ♻️ **COMPAT** | 兼容调整：新增返回字段、放宽校验、改错误消息文案 | 不用动（除非想显示新字段） |
| ⚠️ **BREAKING** | 删字段 / 改字段类型 / 改语义 / 改路径 / 改状态码 / 收紧校验 | **必须改**，CHANGELOG 里写明改哪 |
| 🗑️ **DEPRECATED** | 仍在，但别再依赖；下个 MAJOR 删 | 计划替换 |
| ❌ **REMOVED** | 已删 | 必须删调用 |
| 📝 **DOCS** | 只改文档，线格式没变 | 不用动 |

**前端的最省事变法**：只看 [CHANGELOG.md](CHANGELOG.md) 里 `⚠️ BREAKING` 的条目，其余按需。

---

## 1. 通用约定

### 1.1 Base URL 与同源

| 环境 | Base URL |
|---|---|
| 集群 | `http://172.31.1.15:30099` 或 `http://172.31.0.3:30099`（NodePort，同一 Service `ci-triage-ui`） |
| 本地 | `http://127.0.0.1:8080`（`cfg.http_port`，容器内外都是 **8080**） |

**没有 CORS 中间件**（全仓 `grep add_middleware` 无结果）。前端 SPA 由同一进程挂在 `/ui/`，同源才能调 `/api/*`。要做跨源部署，得先在后端加 `CORSMiddleware`——这是后端改动，不是前端能绕的。

### 1.2 路径归属规则

| 路径 | 行为 | 实现 |
|---|---|---|
| `/api/*`、`/healthz`、`/readyz`、`/metrics`、`/docs`、`/openapi.json`、`/redoc` | 服务端接管；未命中返回 **404 JSON** `{"detail":"Not Found"}` | [web.py:33](../../orchestrator/src/iqe_orchestrator/web.py#L33) `SERVER_PREFIXES` |
| `/` | **302 → `/ui/`**（`content-length: 0`，`location: /ui/`；`include_in_schema=False`，不出现在 OpenAPI） | [web.py:95](../../orchestrator/src/iqe_orchestrator/web.py#L95) |
| `/ui/*` | 真实静态文件直出；命中不到文件回落到 `index.html`（SPA history 深链 `/ui/tasks/xxx` 可用；旧书签 `/ui/cases/xxx` 由 `web-ui/src/router.ts:15-18` 回落） | [web.py:46-66](../../orchestrator/src/iqe_orchestrator/web.py#L46) |
| `/ui/api/xxx` | 返回 **404 纯文本** `not found`（防止把 API 请求当 SPA 壳返回 HTML） | 同上 `:53` |

`web-ui/dist` 不存在时，`/` 变成 **503 纯文本**提示未构建（[web.py:78](../../orchestrator/src/iqe_orchestrator/web.py#L78)）。

### 1.3 错误响应：三种形态，务必分别处理

| 情况 | 状态码 | Body | 例 |
|---|---|---|---|
| 业务错误 | 404 等 | `{"detail": "<英文码>"}` | `{"detail":"task_not_found"}`（旧码 `case_not_found` 已废弃）、`plan_not_found`、`plan_file_missing` |
| 业务错误（**中文**） | 404 | `{"detail": "没有 1999-01-01 的日报"}` | [app.py:238](../../orchestrator/src/iqe_orchestrator/app.py#L238) 是唯一中文 detail |
| 参数校验失败 | 422 | `{"detail":[{type,loc,msg,input,url}]}`（pydantic v2 数组） | 见下 |
| 未登记路径 | 404 | `{"detail":"Not Found"}` | FastAPI 默认 |
| 后端异常 | **500** | **纯文本** `Internal Server Error`（**不是 JSON**） | `GET /api/tasks?limit=-1` 实测 |

`detail` 的类型**不稳定**（string 或 array），现有前端已正确防御（[client.ts:27](../../web-ui/src/api/client.ts#L27) `typeof body?.detail === "string"`）——改这块前先看这行。

```jsonc
// GET /api/tasks?limit=abc → 422（实抓）
{"detail":[{"type":"int_parsing","loc":["query","limit"],
  "msg":"Input should be a valid integer, unable to parse string as an integer","input":"abc"}]}
```

> ⚠️ 后端**不会**在 422 里告诉你"哪个字段是必填"以外的业务约束；`ScanRequest` 全部字段可选，`{"}"` 之外怎么写都合法。

### 1.4 时间格式：两种并存（最容易踩）

| 格式 | 来源 | 例 |
|---|---|---|
| `2026-11-27T08:07:01.047640+00:00` | PostgreSQL `timestamptz` 直出（DB 列） | `task.created_at`、`trace.started_at` |
| `2026-11-27T08:07:02.446Z` | 应用内 `now_iso()`（JSONB blob 里的字段） | `progress.finished_at`、`task_report.written_at` |

`new Date()` 两种都能解析，但**别用字符串比较或 `slice(0,19)`** 判定"同一天"——`+00:00` 与 `Z` 混排会排序错乱。

### 1.5 分页与上限：后端不校验

`limit` 都是裸 `int`，**没有 `ge`/`le`**：

| 传值 | 实测结果 |
|---|---|
| `?limit=0` | 200，`{"items":[],"count":0}` |
| `?limit=-1` | **500 纯文本**（asyncpg 报负 LIMIT） |
| `?limit=99999` | 200 全量（`/api/plans` 实测 0.15 s，但 plans 已 648 行，会一直变慢） |
| `?limit=abc` | 422 |

**前端自己夹住**：`Math.min(Math.max(n, 1), 200)`。后端目前无 offset/cursor，只有 `limit` + 固定倒序（`order by created_at desc`）。

### 1.6 鉴权：无

所有接口（含 `POST`）都没有鉴权，NodePort 30099 局域网可达即可写。节点定义编辑接口上线时会加 `IQE_ADMIN_TOKEN`（见 [09 方案决策 D4](../architecture/09-编排层节点元数据化与热更新方案.md)），届时是 ⚠️ BREAKING。

### 1.7 POST 幂等

`POST /api/scan`、`POST /api/report/daily`、`POST /api/tasks/{task_id}/replay` **都没有幂等键**：连点两次就是两次扫描、两个日报任务、两代 replay。前端按钮必须自己 disable 到响应回来。

---

## 2. 端点索引（64 个）

> **taskid 换代（目标 `v2.0.0`）**：任务台账只有一级，`/api/cases*` 与 `/api/subtasks*` 这两族路径都已下线（已废弃）
> （前者是 004 之前的历史名，后者是 004~007 之间的历史名），现名一律是 `/api/tasks/{task_id}/…`。
> 库里只有一张 `tasks` 表；「一次下发」这一层不占表行，改由 `/api/dispatches` 与 `/api/scans/{scan_id}` 对账（见 §12）。

图例：**UI** = 前端在用（`web-ui/src/api/client.ts`）；— = 前端未调用（测试/手工/排障用）。
定位正文条目：直接页内搜索路径，条目标题格式固定为 ``GET /路径`` 反引号包裹（一端点一节）。
行号是 `client.ts` 的真实行，**改了前端调用要顺手改这里**，`make api-audit` 会核对（UI-LINE）。

| # | 方法 | 路径 | 用途 | UI | 标记 |
|---|---|---|---|---|---|
| 1 | GET | `/healthz` | 进程活着 | ✅ :53 | `v1.0.0` |
| 2 | GET | `/readyz` | 依赖就绪（探针用） | ✅ :54 | `v1.0.0` |
| 3 | GET | `/metrics` | Prometheus 文本 | — | `v1.0.0` |
| 4 | GET | `/api/counters` | 同上，给页面用 | ✅ :55 | `v1.0.0` |
| 5 | GET | `/api/config` | 开关快照 + 节点世代 + 构建指纹（版本 / 构建号） | ✅ :224 | `v1.0.0` |
| 6 | POST | `/api/scan` | 触发一轮巡检（下发 monitor，派生 task） | ✅ :75 | `v1.0.0` |
| 7 | GET | `/api/scans` | 扫描历史 | ✅ :67 | `v1.0.0` |
| 8 | GET | `/api/scenarios` | 可用 mock 场景清单 | ✅ :57 | `v1.0.0` |
| 9 | POST | `/api/report/daily` | 触发日报生成 | ✅ :121 | `v1.0.0` |
| 10 | GET | `/api/daily-report` | 读某天日报 | ✅ :227 | `v1.0.0` |
| 11 | GET | `/api/tasks` | task 台账（过滤） | ✅ :131 | `v1.0.0` 起（`v2.0.0` 改名，旧名 `/api/cases` 已废弃） |
| 12 | GET | `/api/tasks/{task_id}` | 单条 task（行 + plan/trace/evidence） | ✅ :141 | `v1.0.0` 起（`v2.0.0` 改名） |
| 13 | GET | `/api/tasks/{task_id}/detail` | 详情页一次取齐（11 段） | ✅ :144 | `v1.0.0` 起（`v2.0.0` 改名） |
| 14 | GET | `/api/tasks/{task_id}/trace` | 只要执行轨迹 | — | `v1.0.0` 起（`v2.0.0` 改名） |
| 15 | GET | `/api/tasks/{task_id}/plan` | 只要封存计划 | — | `v1.0.0` 起（`v2.0.0` 改名） |
| 16 | GET | `/api/tasks/{task_id}/plan.yaml` | 计划原文 YAML | ✅ :156 | `v1.0.0` 起（`v2.0.0` 改名） |
| 17 | GET | `/api/tasks/{task_id}/evidence` | 只要证据 | — | `v1.0.0` 起（`v2.0.0` 改名） |
| 18 | POST | `/api/tasks/{task_id}/replay` | 重跑一代（gen+1）；`mode=from_checkpoint` 时间旅行重放 / `golden_dataset` 422 | ✅ :153 | `v1.0.0` 起（`v2.0.0` 改名；三态扩展 `v1.4.0`） |
| 19 | GET | `/api/plans` | 计划列表 | ✅ :158 | `v1.0.0` |
| 20 | GET | `/api/workflows` | 工作流注册表 + mode 规则 | ✅ :165 | `v1.0.0` |
| 21 | GET | `/api/stats` | 8 组分组统计 | ✅ :59 | `v1.0.0` |
| 22 | GET | `/api/totals` | 首页 5 个 KPI | ✅ :58 | `v1.0.0` |
| 23 | GET | `/api/dlq` | 死信队列 | ✅ :221 | `v1.0.0` |
| 24 | POST | `/api/ops/inject` | 故障注入（幂等/DLQ 演示） | ✅ :231 | `v1.0.0` |
| 25 | GET | `/api/agents/contracts` | 12 个 agent 默认字段 + demos 样例 | ✅ :168 | `v1.1.0` |
| 26 | PUT | `/api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向的契约 | ✅ :176 | `v1.1.0` |
| 27 | POST | `/api/agents/contracts/validate` | 契约字段校验（不落库） | ✅ :184 | `v1.1.0` |
| 28 | GET | `/api/workflows/modes` | 画布 palette + 内置默认流程 | ✅ :190 | `v1.1.0` |
| 29 | GET | `/api/workflows/drafts/{key}` | 读编排草稿（`default` 只读） | ✅ :193-196 | `v1.1.0` |
| 30 | PUT | `/api/workflows/drafts/{key}` | 保存编排草稿 | ✅ :193-196 | `v1.1.0` |
| 31 | GET | `/api/inspections` | 巡检计划列表 + 策略清单 | ✅ :78-80 | `v1.2.0` |
| 32 | POST | `/api/inspections` | 建巡检计划（201） | ✅ :78-80 | `v1.2.0` |
| 33 | PUT | `/api/inspections/{plan_id}` | 改计划 / 启停 | ✅ :82-87 | `v1.2.0` |
| 34 | DELETE | `/api/inspections/{plan_id}` | 删计划 | ✅ :82-87 | `v1.2.0` |
| 35 | POST | `/api/inspections/{plan_id}/run` | 人工立刻跑一轮 | ✅ :91 | `v1.2.0` |
| 36 | GET | `/api/inspections/{plan_id}/execs` | 某计划的执行台账 | ✅ :96 | `v1.2.0` |
| 37 | GET | `/api/inspection-executions` | 跨计划的执行台账 | ✅ :99 | `v1.2.0` |
| 38 | GET | `/api/jenkins/status` | Jenkins 配了没 / 连得上没 | ✅ :100 | `v1.2.0` |
| 39 | GET | `/api/jenkins/pipelines` | 建计划时选的 pipeline | ✅ :103 | `v1.2.0` |
| 67 | GET | `/api/jenkins/envs` | 巡检环境清单（三层第一层，路由在 jenkins_env_api.py，include_router 挂载） | ✅ :106 | `v1.4.0` |
| 68 | POST | `/api/jenkins/envs` | 新建巡检环境（201） | ✅ :108 | `v1.4.0` |
| 69 | PUT | `/api/jenkins/envs/{env_id}` | 更新巡检环境 | ✅ :110 | `v1.4.0` |
| 70 | DELETE | `/api/jenkins/envs/{env_id}` | 删除巡检环境 | ✅ :115 | `v1.4.0` |
| 71 | POST | `/api/jenkins/envs/{env_id}/test` | 环境连通性测试：拉 job 树数 job（新建环境子表单实时用） | ✅ :118 | `v1.4.0` |
| 40 | POST | `/api/dev/agents/{stage}/send` | 「点我试试」投一条自定义数据 | ✅ :240 | `v1.2.0` |
| 41 | GET | `/api/bus/topology` | 交换机 / 12 条边界 / 死信现值 | ✅ :249 | `v1.2.0` |
| 42 | PUT | `/api/bus/agents/{key}` | 下发某条边界的队列配置 | ✅ :257 | `v1.2.0` |
| 43 | GET | `/api/bus/queues` | broker 队列堆积现值 | ✅ :265 | `v1.2.0` |
| 44 | GET | `/api/bus/queues/{queue}/peek` | 队列里最近几条命令（内存摘要） | ✅ :271 | `v1.2.0` |
| 45 | GET | `/api/bus/changes` | 总线配置变更审计 | ✅ :277 | `v1.2.0` |
| 46 | GET | `/api/bigscreen/snapshot` | 大屏一帧全量快照 | ✅ :65 | `v1.2.0` |
| 47 | GET | `/api/dispatches` | 下发批次台账（一次 monitor 触发派生了哪些 task） | ✅ :146 | `v2.0.0` |
| 48 | GET | `/api/trigger/{rand16}` | 只记得 taskid 最后 16 位时的反查 | ✅ :149 | `v2.0.0` |
| 49 | GET | `/api/scans/{scan_id}` | 单轮巡检详情（scan 行 + 它的下发批次 + 这批 task） | ✅ :151 | `v2.0.0` |
| 50 | POST | `/api/workflows/drafts/{key}/publish` | 草稿发布为新版本并立即接管执行（422 逐条违规） | ✅ :203 | `v1.3.0` |
| 51 | GET | `/api/workflows/versions` | 画布版本列表（新→旧，含 active 标记） | ✅ :207 | `v1.3.0` |
| 52 | POST | `/api/workflows/versions/{version}/activate` | 回滚/切换生效版本（404=不存在） | ✅ :209 | `v1.3.0` |
| 53 | POST | `/api/workflows/deactivate` | 撤下画布接管，新任务回落内置链路 | ✅ :214 | `v1.3.0` |
| 54 | GET | `/api/workflows/active` | 当前接管状态与生效版本（WorkflowPage 徽标/大屏共用） | ✅ :219 | `v1.3.0` |
| 55 | POST | `/api/workflows/{key}/run` | 手动触发一条 workflow（显式起始节点；画布接管时按当下 active 版本钉住） | — | `v1.1.0` |
| 56 | POST | `/api/review-breakpoints` | 给运行中任务的某一步设一次性断点（201） | ✅ :283-285 | `v1.4.0` |
| 57 | GET | `/api/review-breakpoints` | 查断点清单（可按 task_id 过滤） | ✅ :283-285 | `v1.4.0` |
| 58 | DELETE | `/api/review-breakpoints/{task_id}/{step_id}` | 拆断点（404=不存在） | ✅ :291 | `v1.4.0` |
| 59 | GET | `/api/review-pauses` | 查暂停台账（可按 status/limit 过滤，含 agent_output） | ✅ :295 | `v1.4.0` |
| 60 | POST | `/api/review-pauses/{pause_id}/resume` | 人工决定：confirm / override / reject（202=已接受，非已跑完） | ✅ :317 | `v1.4.0` |
| 61 | GET | `/api/tasks/{task_id}/checkpoints` | 状态快照链（get_state_history，`?gen=&limit=`，最新在前） | — | `v1.4.0` |
| 62 | GET | `/api/tasks/{task_id}/checkpoints/{checkpoint_id}` | 时间旅行查看任意快照（get_state with checkpoint_id） | — | `v1.4.0` |
| 63 | GET | `/api/review-pauses/{pause_id}` | 待裁决卡片完整上下文（pause + task + interrupt + 节点声明 + 断点来源） | — | `v1.4.0` |
| 64 | GET | `/api/tasks/{task_id}/pauses` | 暂停台账 × checkpoint 交叉视图（每次暂停的 checkpoint_id 与决定） | ✅ :301 | `v1.4.0` |
| 65 | GET | `/api/review-pauses/stats` | 效能口径（doc 16 §5.3）：响应时延 P50/P90 + 恢复扫描累计 + 命中率（N5 软删审计后接真值，全新库为 null） | ✅ :306 | `v1.4.0` |
| 66 | GET | `/api/review-pauses/counts` | 按 task 聚合暂停台账（waiting/done/latest，latest 倒序）：任务下拉「暂停×N」徽标数据源 | ✅ :304 | `v1.4.0` |

外加非 API 路由：`/` 302、`/ui/*` SPA、`/bigscreen3d/` 大屏静态页（§7）、`/docs`、`/openapi.json`；
以及一条 WebSocket：`WS /ws/bigscreen`（升级协议，不走 REST，见 §11 末尾）。

---

## 3. 探活与观测

### `GET /healthz`

`since v1.0.0` · 前端在用：[client.ts:48](../../web-ui/src/api/client.ts#L48) → HealthPage

**进程级**存活，不查任何依赖，恒定 200。

```json
{"status":"ok","svc":"orchestrator","started_at":"2026-11-27T06:06:29.783Z",
 "plan_mode":"auto","scheduler_enabled":true}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | string | 恒 `"ok"` |
| `svc` | string | 恒 `"orchestrator"` |
| `started_at` | string(`Z`) | 进程启动时刻 |
| `plan_mode` | string | `auto` \| `strict` \| `llm_only` |
| `scheduler_enabled` | bool | 定时器是否开 |

### `GET /readyz`

`since v1.0.0` · 前端在用：[client.ts:49](../../web-ui/src/api/client.ts#L49)

**就绪**门闩：队列声明完 + DB 迁移完 + 网关与计划层就位。**启动期返回 503**，前端要把 503 当正常态处理。

| 状态 | Body |
|---|---|
| 200 | `{"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"2026-11-27.4","degraded_config":false}` |
| 503 | `{"status":"starting","svc":"orchestrator"}` ← [app.py:186](../../orchestrator/src/iqe_orchestrator/app.py#L186) |

**未发布字段（doc 09 P4，随 v1.1.0 定版）**：`nodes_version` = 本进程生效的节点配置世代；
`degraded_config=true` 表示 PG 里的版本没读上来、正在跑镜像内基线，**要当异常展示**，不是正常态。

### `GET /metrics`

`since v1.0.0` · 前端未调用（Prometheus 抓取用）

`text/plain`。⚠️ **没有 `# TYPE` / `# HELP` 元数据行**（自研 `Counters.render()`，[logs.py](../../orchestrator/src/iqe_orchestrator/common/logs.py)），严格解析器会报错；Grafana/Prometheus 目前能容忍。改这里要同步 07 文档的指标表。

### `GET /api/counters`

`since v1.0.0` · 前端在用：[client.ts:50](../../web-ui/src/api/client.ts#L50) → HealthPage

与 `/metrics` 同一份文本（[app.py:487](../../orchestrator/src/iqe_orchestrator/app.py#L487)），只是走 `/api` 前缀。注意 `request<string>()` 依赖 `content-type` 不含 `application/json` 才走 `.text()`——若给 `/metrics` 加了 JSON，这里会一起坏。

### `GET /api/config`

`since v1.0.0` · 前端在用：[AppShell.vue:39](../../web-ui/src/components/AppShell.vue#L39)（**绕过 client.ts 的裸 fetch**）

```json
{"plan_mode":"auto","scan_interval_s":3600,"repro_enabled":true,"ticket_autocreate":true,
 "nodes":{"nodes_version":"2026-11-27.4","nodes_sha":"47f46cdd7a15",
          "nodes_origin":"pg:2026-11-27.4","degraded_config":false,
          "nodes_history":[{"version":"2026-11-27.4","sha":"47f46cdd7a15","origin":"pg:2026-11-27.4"}]},
 "build":{"version":"0.8.0","build_number":"20261204-1625-8191864-a675f11580e1",
          "tag":"v0.8.0-20261204-1625-8191864-a675f11580e1","git_sha":"8191864",
          "built_at":"2026-12-04T08:25:00Z",
          "image":"172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:v0.8.0-20261204-1625-8191864-a675f11580e1",
          "origin":"env","fingerprint_broken":false}}
```

只暴露 6 个开关 + 节点配置世代 + 构建指纹（[app.py](../../orchestrator/src/iqe_orchestrator/app.py) 的 `api_config`），不是全量配置。密码类字段永不出现。

**`build` 段（C8）= 这个实例是哪一版、哪一次构建**，设置页「关于」显示的就是它：

- `version` 来自仓库根 `VERSION` 文件，只有人改（`make version-set V=0.9.0`），四处版本声明由 `tools/build_stamp.py` 同步，`make gen-check` 会拦不一致。
- `build_number` 每次构建自动产生：`<时间>-<git 短 sha>[-dirty]-<12 位内容哈希>`。**不另立台账**——它就是那次构建的镜像 tag 去掉 `v<version>-` 之后那一段。
- 于是 `tag = v<version>-<build_number>`：拿构建号在 Harbor 按 tag 搜（或 `make image-for-build N=<构建号>`）就能定位那次构建的镜像与 digest。
- `origin` 说明指纹从哪来（优先级：环境变量 > 指纹文件 > 包声明）：`env`（环境变量指认）· `image`（只有 `/etc/iqe/build_info.json`）· `source`（本机源码跑，**没有构建号**，`build_number`/`tag` 为 `null`）。
  本仓库的两个 Dockerfile 同时写了 ENV 与指纹文件，所以正式镜像里实测报 `env`；只烘文件不设 ENV（自建镜像）才报 `image`。本机 `make run-local` 报 `source`。
- `image` 是完整镜像引用（registry + repo + tag）。**界面上不展示这一行**——太长，而且 Harbor 与 `docker inspect` 里都有；需要它就从本接口的 `build.image` 取。
- `fingerprint_broken: true` 表示指纹文件读坏了（不是没读到）——这时界面上的空值意味着"坏了"，不是"没构建过"。

**`nodes` 段是未发布内容（doc 09 P4，随 v1.1.0 定版）**：`nodes_sha` 只给前 12 位；
`nodes_history` 是**本进程**换过的世代（新 → 旧，最多 10 条），不是库里的完整历史。
改配置要等 P5 的 `/api/admin/nodes/*`，现在读它是只读的。

> 🗑️ 建议前端把这条裸 fetch 收进 `client.ts`，否则接口变更审计扫不到它（审计工具确实扫到了：见 §8）。

---

## 4. 扫描与日报

### `POST /api/scan`

`since v1.0.0` · 前端在用：[client.ts:62-67](../../web-ui/src/api/client.ts#L62) → OverviewPage

**有副作用**：向 monitor 下发一次扫描（触发 id `task_<32位时间戳>_<16位随机>`，不占 `tasks` 行）→ 每条 pipeline 的观察派生成一条 task 并立即驱动图。`wait=true` 时会 `drain()` 等所有 task 跑完才返回（**可能几十秒**，注意前端超时与 nginx 超时）。

请求体（全部可选，[app.py:73-78](../../orchestrator/src/iqe_orchestrator/app.py#L73)）：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `scenario` | string\|null | `null` | mock 场景名，见 `/api/scenarios`；`null` = `default` |
| `lookback` | string | `"24h"` | 透传给 Monitor，后端不解析 |
| `jobs_filter` | string[]\|null | `null` | 透传 |
| `pipelines` | list[{name,url?}]\|null | `null` | 手填要巡检的 Jenkins pipeline（名字或完整 URL，**后端不校验合法性**）；与 `GET /api/jenkins/pipelines` 走同一套编排逻辑 |
| `wait` | bool | `true` | ⚠️ 默认同步等 task 跑完；UI 想立刻返回要显式传 `false` |

成功（`status="done"`）：

```jsonc
{"scan_id":"01M8E0P7V7RP2JW130EGH71KCK","run_id":"01M8E0P7V7RP2JW130EGH71KCM",
 "status":"done",
 "counts":{"dispatches":1,"observed":3,"promoted":1,"suppressed":0,"tasks_created":1,
           "errors_promoted":1,"observed_only":0},   // 巡检计划触发时多一个 "plan_id"
 "dispatch_task_ids":["task_20261125091203181234567890123456_ab12cd34ef56ab78"],
 "dispatch_detail":[{/* 每次下发一条：dispatch_task_id / pipeline / status / 派生 task 数 */}],
 "tasks":[{/* 这一轮派生出的 task 行，字段同 GET /api/tasks（不带 stage_count/last_at） */}],
 "observations":[/* Monitor 原始观察，见 trace[0].output.observations */]}
```

Monitor 失败（**HTTP 200，不是 4xx**）：

```json
{"scan_id":"…","status":"blocked",
 "counts":{"dispatches":0,"observed":0,"promoted":0,"suppressed":0,"tasks_created":0},
 "dispatch_task_ids":[],"dispatch_detail":[],"tasks":[],"error":{"code":"…","message":"…"}}
```

> ⚠️ 换代提醒：旧口径里的 `counts.cases_created` 与响应里的 `cases` 数组都不存在了，现名是 `counts.tasks_created` 与 `tasks`；
> 下发那一层另有 `dispatch_task_ids` / `dispatch_detail`（`counts.dispatches` = 这一轮下发了几次）。

> ⚠️ **`status:"blocked"` 也是 200**。前端判成功要看 `body.status`，不能只看 HTTP 码（[client.ts](../../web-ui/src/api/client.ts) 目前只按 HTTP 码抛错 → blocked 会被当成功显示空结果）。

### `GET /api/scans`

`since v1.0.0` · 前端在用：[client.ts:56](../../web-ui/src/api/client.ts#L56)

`?limit=`（默认 30）。返回 `{"items":[…]}`，每项 8 字段（`scans` 表全列，[db.py:433](../../orchestrator/src/iqe_orchestrator/common/db.py#L433)）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `scan_id` / `run_id` | string | |
| `scenario` | string\|null | |
| `started_at` / `finished_at` | string(`+00:00`) / null | 进行中时 `finished_at=null` |
| `status` | string | `running` \| `done` \| `blocked` |
| `counts` | object | 同 `POST /api/scan` 的 `counts` |
| `error` | object\|null | |

### `GET /api/scenarios`

`since v1.0.0` · 前端在用：[client.ts:52](../../web-ui/src/api/client.ts#L52)

给「触发扫描」面板下拉用。

```jsonc
{"feed_scenarios":["aborted_infra"],
 "agent_scenarios":{"triage":[…],"reviewer":[…],"remediation":[…],
                    "reproduction":[…],"regression":[…],"ticketing":[…]},
 "plans":[],
 "note":"source_unavailable 场景故意没有夹具文件，用于验证 Monitor 的 blocked 路径"}
```

| 字段 | 说明 |
|---|---|
| `feed_scenarios` | `fixtures/ci_feed/*.json` 的文件名 |
| `agent_scenarios` | 每个 stage 的剧本名；**monitor 不在里面**（monitor 由 feed 驱动） |
| `plans` | `fixtures/plans/*.yaml`；线上镜像里为空 → LLM 计划实际读不到 fixture，会回落 `internal_ok` |
| `note` | 固定文案，`source_unavailable` 用于演练 blocked |

### `POST /api/report/daily`

`since v1.0.0` · 前端在用：[client.ts:64-65](../../web-ui/src/api/client.ts#L64)

| 字段 | 类型 | 默认 |
|---|---|---|
| `day` | string\|null | `null` = `REPORT_TZ` 下的今天（`YYYY-MM-DD`） |

返回（[reporting.py](../../orchestrator/src/iqe_orchestrator/reporting.py)）：

```json
{"day":"2026-11-27","status":"ok",
 "output":{"day":"2026-11-27","report_md":"# …","metrics":{…}},
 "error":null,
 "key":"inject-…:daily1:1"}
```

> ⚠️ `status` 取 agent 派发结果 `ok` \| `blocked` \| `retryable` \| `expired`，**同样是 200**。只有 `ok` 才会落库，`blocked` 时数据没写进去但 HTTP 成功。
> 📌 已知缺陷：定时器版本的日报（[scheduler.py:68](../../orchestrator/src/iqe_orchestrator/scheduler.py#L68)）参数顺序错，**定时触发这条路是坏的**，只有这个接口能用。

### `GET /api/daily-report`

`since v1.0.0` · 前端未调用

`?day=YYYY-MM-DD`（默认今天）。

| 状态 | Body |
|---|---|
| 200 | `{day, report_md, metrics}`（`daily_reports` 表；`metrics.tasks` 是 taskid 数组，实测 200 项；报表正文表头仍写「案例总数」，那是内部 key `cases_total` 的历史名，见 [reporting.py:112](../../orchestrator/src/iqe_orchestrator/reporting.py#L112)） |
| 404 | `{"detail":"没有 1999-01-01 的日报"}` ← **中文 detail，全仓唯一** |

---

## 5. Task（唯一一级任务台账）

> 任务只有一级：一行 = 一条 task，主键就是 taskid（三段式 `task_<32位时间戳>_<16位随机>_<0 或另一个16位随机>`）。
> 「一次下发给 monitor 的触发」不是一张表、也没有自己的端点族，它落在 `tasks.dispatch_task_id` 与
> `scans.dispatch_task_ids` 上，用 §12 的 `/api/dispatches`、`/api/trigger/{rand16}`、`/api/scans/{scan_id}` 对账。

### `GET /api/tasks`

`since v1.0.0`（旧名 `/api/cases`，已废弃） · 前端在用：[client.ts:123-131](../../web-ui/src/api/client.ts#L123) → OverviewPage

查询参数（都可省略，**无校验**）：`status`、`signal`（`none`\|`error`）、`plan_source`（`workflow`\|`llm`\|`builtin`）、
`scan_id`、`dispatch_task_id`（按下发批次对账，传 `task_<ts32>_<rand16>`）、`limit`（默认 100，见 [§1.5](#15-分页与上限后端不校验)）。

返回 `{"items":[…], "count": <items 长度>}`。每项 = **`tasks` 表 23 列 + 2 个计算列**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `task_id` | string | taskid 三段式；legacy 行（007 之前建的）保留原 id，没有 `task_` 前缀 |
| `run_id` / `scan_id` | string / null | |
| `source` | string | 如 `mock-jenkins` |
| `job` / `build` | string / int\|null | |
| `signal` | `none`\|`error` | |
| `signature` | string\|null | |
| `status` | string | 状态机当前态，词表见 [§5.1](#51-task-status-词表16-个) |
| `workflow_key` | string\|null | `s1_observe_only`/`s2_full`/`s3_test_no_repro` |
| `plan_id` | string\|null | |
| `plan_source` | string\|null | `workflow`\|`llm`\|`builtin` |
| `priority` | int | `signal=="error"` → 1，否则 3 |
| `scenario_hint` | string\|null | mock 场景 |
| `progress` | object | **运行态快照**，见 [§5.2](#52-progress-blob-进行中与完成后键集不同-) |
| `payload` | object | `{observation:{…}}`（monitor 观测原文） |
| `blocked_reason` | string\|null | 如 `graph_crash: …` |
| `task_report` | object\|null | 结案报告（`reporting.subtask` 产出；列名在 007 之前是 `subtask_report`） |
| `pipeline` / `pipeline_url` | string\|null | 007 从旧 pipeline 级 `tasks` 表合并过来的列 |
| `dispatch_task_id` | string\|null | 这次下发的触发 id `task_<ts32>_<rand16>`；legacy 行为 `null` |
| `created_at` / `updated_at` | string(`+00:00`) | |
| **`stage_count`** | int | 计算列：该 task 的 `stage_runs` 数 |
| **`last_at`** | string(`+00:00`)\|null | 计算列：最近一次 `started_at` |

> ⚠️ `stage_count` / `last_at` **只在列表接口有**，`GET /api/tasks/{task_id}` 的 `task` 对象里**没有**（[db.py:231-262](../../orchestrator/src/iqe_orchestrator/common/db.py#L231) vs [:226-230](../../orchestrator/src/iqe_orchestrator/common/db.py#L226)）。详情页别复用列表的类型。
> ♻️ `progress` 在列表里保证非 null（[app.py:680-681](../../orchestrator/src/iqe_orchestrator/app.py#L680) 兜成 `{}`），但详情接口不兜。

#### 5.1 task `status` 词表（16 个）

权威在 [plan.py:32-48](../../orchestrator/src/iqe_orchestrator/plan.py#L32) `STATUS_ENUM`：`created` `triaged` `routed_internal` `routed_external` `remediated` `fix_verified` `fix_approved` `reproduced` `regression_checked` `bisected` `ticketed` `ticket_approved` `reported` `closed` `closed_rejected` `blocked`。终态只有 3 个会真正落地（[graph.py:49](../../orchestrator/src/iqe_orchestrator/graph.py#L49) `TERMINAL_STATUSES`，收敛逻辑在 [graph.py:827-854](../../orchestrator/src/iqe_orchestrator/graph.py#L827) `_finalize`）：`closed` / `closed_rejected` / `blocked`。

#### 5.2 `progress` blob：**进行中与完成后键集不同** ⚠️

| 键 | 进行中（`_persist` [graph.py:802](../../orchestrator/src/iqe_orchestrator/graph.py#L802)） | 完成后（`_run` [:264](../../orchestrator/src/iqe_orchestrator/graph.py#L264)） |
|---|---|---|
| `cursor` `step_status` `attempts` `completed` `loops` `review_loop_seq` `jump_count` `gen` `plan_id` `plan_source` `workflow_key` `degraded` | ✅ | ✅ |
| `plan_steps[].timeout_s` | ❌（元素只有 `id`/`stage`/`mode`） | ✅（多一个 `timeout_s`） |
| `requested_focus` | ✅ | ❌ **完成后就没了** |
| `updated_at` | ✅ | ❌ |
| `terminal_from` | ❌ | ✅ |
| `finished_at` | ❌ | ✅ |

前端要按"并集 + 可空"写类型，不能假设键恒定。`progress.plan_steps` 是**渲染步骤链的关键**（[StepChain.vue](../../web-ui/src/components/StepChain.vue) 在用）。

### `GET /api/tasks/{task_id}`

`since v1.0.0`（旧名 `/api/cases/{id}`，已废弃） · 前端在用：[client.ts:132-141](../../web-ui/src/api/client.ts#L132)
（详情页一次取齐走 `/api/tasks/{task_id}/detail`，本端点给排障脚本与轻量轮询用）

```jsonc
{"task":{/* tasks 23 列，无 stage_count/last_at */},
 "dispatch_task_id":"task_20261125091203181234567890123456_ab12cd34ef56ab78" | null,
 "trigger_rand":"ab12cd34ef56ab78" | null,   // 由 task_id 现算：legacy 行为 null
 "plan":{…12 列} | null,
 "trace":[…],       // 见 §5.3
 "evidence":[…]}    // 见 §5.4
```

404 → `{"detail":"task_not_found"}`。`plan` 可为 `null`（task 还没定计划就崩了）。
`dispatch_task_id` / `trigger_rand` 是 v2 新增键：**老前端读不到也不会出错**，但 legacy 行给的是 `null`（不是空串）。

#### 5.3 `trace[]` 元素（= `stage_runs` 全 15 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | |
| `task_id` | string\|null | v2 里这一列就是 taskid。**巡检下发的 monitor 行填的是「下发触发 id」**（`task_<ts32>_<rand16>`），它不在 `tasks` 表里，所以不会出现在任何一条 task 的 trace 中；legacy 行仍是 `null` |
| `run_id` / `scan_id` | string / null | |
| `stage` / `step_id` / `mode` | string | 巡检下发的 `step_id` 是 `scan{i}`，`attempt` 固定 1 |
| `attempt` | int | 从 1 起 |
| `status` | string | `dispatched`\|`done`\|`blocked`\|`failed`\|`expired`\|`timeout`\|`late` |
| `idempotency_key` | string | **`{task_id 或 run_id}:{step_id}:{attempt}`**，全局唯一 |
| `started_at` / `finished_at` | string / null | |
| `latency_ms` | int\|null | |
| `output` | object\|null | 该 stage 的出参（结构随 stage/mode 变化，见 07 契约表） |
| `error` | object\|null | |

> ⚠️ `trace` 的 SQL 是 `s.task_id=$1 or (s.task_id is null and s.run_id=$2 and s.stage='monitor')`（[db.py:375-387](../../orchestrator/src/iqe_orchestrator/common/db.py#L375)）。
> 后半段是给 **007 之前的 legacy 行**留的口子：新库的 monitor 行带着触发 id（`task_id` 非 null），不再被并进来。
> 判据：新库某条 task 的 trace 里第一条通常是 `triage.classify` 而不是 `monitor.scan`；要看那轮 monitor 做了什么，走 `GET /api/scans/{scan_id}` 或日志里的 `scan_dispatched`。

#### 5.4 `evidence[]` 元素

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | |
| `task_id` / `scan_id` | string / null | |
| `stage` / `kind` | string | kind 如 `distilled_log` |
| `uri` | string\|null | |
| `meta` | object | 如 `{note, fingerprint, original_bytes, distilled_bytes, distiller_version}` |
| **`excerpt`** | string\|null | **不是 `body`**——SQL 里 `left(body,400) as excerpt`（[db.py:162](../../orchestrator/src/iqe_orchestrator/common/db.py#L162)），最多 400 字符，全文取不到 |
| `created_at` | string(`+00:00`) | |

### `GET /api/tasks/{task_id}/detail`

`since v1.0.0`（旧名 `/api/cases/{id}/detail`，已废弃） · 前端在用：[client.ts:142-144](../../web-ui/src/api/client.ts#L142) → TaskDetailPage

详情页专用的聚合视图，11 段一次取齐（[app.py:1272-1310](../../orchestrator/src/iqe_orchestrator/app.py#L1272)）：

```jsonc
{"task":{…}, "plan":{…}|null, "plan_yaml":"plan_id: …\n…",   // 字符串，可为 null
 "trace":[…], "evidence":[…],
 "tickets":[…], "reviews":[…], "remediations":[…],
 "verifications":[…], "regressions":[…], "kb_entries":[…]}
```

| 段 | 来源表 | 排序 |
|---|---|---|
| `tickets` | `tickets` | 无 |
| `reviews` | `reviews` | `order by id` |
| `remediations` / `verifications` / `regressions` | 同名表 | 无 |
| `kb_entries` | `kb_entries` | `order by id desc` |

⚠️ 6 次 select **没有事务快照**，跑动中的 task 可能出现"trace 比 reviews 新"的轻微撕裂；轮询中的详情页要容忍。404 → `task_not_found`。

### `GET /api/tasks/{task_id}/trace`

`since v1.0.0`（旧名已废弃） · 前端**未调用**（`detail` 已覆盖）· 排障第一入口

返回 `{"items":[…stage_runs…]}`，元素 15 键，与 `GET /api/tasks/{task_id}` 响应里的 `trace` 段同构。
列集合与 monitor 行的归属规则见 §5.3；**别按 `task_id` 对结果二次过滤**（legacy 行可能带着别人的 `run_id` 混进来）。

404：`task_not_found`

### `GET /api/tasks/{task_id}/plan`

`since v1.0.0`（旧名已废弃） · 前端**未调用**

返回 `plans` 表 12 列，**顶层平铺**（不包 `plan` 这层）：
`plan_id` `task_id`（007 之前的历史列名是 `subtask_id`） `source` `workflow_key` `degraded` `file_path` `yaml_sha256` `validator`(`plan-validator/v1`) `steps`(数组，元素 `{id,stage,mode,timeout_s,max_attempts}`) `rationale` `model`(`null` 或模型名) `created_at`。

404：`plan_not_found`

### `GET /api/tasks/{task_id}/evidence`

`since v1.0.0`（旧名已废弃） · 前端**未调用**

返回 `{"items":[…]}`，元素 9 键：`id` `task_id` `scan_id` `stage` `kind` `uri` `meta`(对象) `excerpt` `created_at`。

⚠️ 两个坑：正文只有 **`excerpt`**（`left(body,400)`，`db.py:162`），**没有 `body` 字段**；且它是 JSON **不是文件下载**（`Content-Type: application/json`，`uri` 常为 `null`）。
本端点**不做 404**：传不存在的 `task_id` 返回空数组。

### `GET /api/tasks/{task_id}/plan.yaml`

`since v1.0.0`（旧名已废弃） · 前端在用：[client.ts:156](../../web-ui/src/api/client.ts#L156)（拼 URL 直接下载）

`Content-Type: application/yaml`（**不是 JSON**）。封存文件的落盘路径是 `<plans_dir>/<task_id>/<plan_id>.yaml`。

| 404 | 含义 |
|---|---|
| `plan_not_found` | DB 里没有计划记录 |
| `plan_file_missing` | DB 有记录但文件不在了 ← **`/var/lib/ci-triage` 是 emptyDir，Pod 重建后必然出现** |

> ⚠️ 前端处理 `plan_file_missing` 要有兜底文案（"封存文件已随 Pod 重建丢失"），否则用户看到的是天书。

### `POST /api/tasks/{task_id}/replay`

`since v1.0.0`（旧名已废弃；`v1.4.0` 扩展三态） · 前端在用：[client.ts:152-155](../../web-ui/src/api/client.ts#L152)

**A4 三态 replay**（[doc 16 §3.2](../architecture/16-Checkpoint-Pause-Review标准API与测试策略.md)）。
Body 可选（老调用方不带 body = `mode:new_gen`，行为零变化）：
`{"mode":"new_gen|from_checkpoint|golden_dataset", "from_checkpoint_id"?:str, "include_pauses"?:bool}`。

- `new_gen`（默认）：重跑一代（[graph.py](../../orchestrator/src/iqe_orchestrator/graph.py) `replay_task`）：
  `gen+1`、新 LangGraph 线程 `{task_id}#{gen}`、`attempts` 从库里 `max_attempt_by_step` 续排、状态打回 `created`。
- `from_checkpoint`：**同 gen 时间旅行重放**（`replay_from_checkpoint`）——
  `from_checkpoint_id` 必填（61 端点拿 checkpoint_id）；checkpoint 之前的节点不重跑，
  之后全重放（dispatch 重发由 A1 缓存吸收，interrupt 重新触发等新的人工决定）。
- `golden_dataset`：422，归 D2 批量评测未实现（契约 IC-D-02）。
- **暂停中任务（waiting_review）默认放行**（2026-12-10 拍板，doc 16 §6-2）：
  `mode=new_gen` 直通换代，且旧 gen 等待中的暂停**一并作废**（pause 行走终态 done +
  `action=abandoned_by_replay, actor=system` 决定落库，堵住 replay 后跨 gen resume 注入）；
  `mode=from_checkpoint` 对暂停中任务仍 409（同 gen 续跑与在途 interrupt 冲突，须先裁决）。
  `include_pauses` 目前仅显式入参位，不改变暂停行为。

接口内 `sleep(0.2)` + `drain()`，**响应可能数秒**。

> ⚠️ 换代（new_gen）会把 `progress` **整体覆盖**成 `{"gen":…, "replayed_at":…}`，
> 旧的 `cursor` / `step_status` / `loops` 键先清空、随着下一步 `_persist` 再长回来。详情页读 `progress` 要按"键可能缺"处理。

| 结果 | HTTP | Body |
|---|---|---|
| new_gen 成功 | 200 | `{"ok":true,"task_id":"…","gen":2}` |
| from_checkpoint 成功 | 200 | `{"ok":true,"task_id":"…","gen":1,"mode":"from_checkpoint","checkpoint_id":"…"}` |
| task 不存在 | **404** | `{"detail":"task_not_found"}` |
| from_checkpoint 且 checkpoint 不属于该 task 当前 gen | 404 | `{"detail":"checkpoint_not_found"}` |
| 暂停中任务 / worker busy | 409 | `{"detail":"paused_task_replay_policy_tbd: …"}` / `{"detail":"busy"}` |
| mode 非法 / golden_dataset / 缺 from_checkpoint_id / from_checkpoint_id 出现在 new_gen | 422 | `{"detail":"…"}` |

> ⚠️ 成功响应 `ok:true` **不代表跑成功**，只代表已启动。真结果要回查 `GET /api/tasks/{task_id}`（`progress.gen` 与 `status`）。

---

## 6. 计划 / 工作流 / 统计 / 运维

### `GET /api/plans`

`since v1.0.0` · 前端在用：[client.ts:79](../../web-ui/src/api/client.ts#L79) → PlansPage

`?limit=`（默认 50）。`{"items":[…]}`，每项 12 列同上 `/plan`。

### `GET /api/workflows`

`since v1.0.0` · 前端在用：[client.ts:86-92](../../web-ui/src/api/client.ts#L86) → OverviewPage / PlansPage

```jsonc
{"items":[{"key":"s2_full","title":"完整流水线…","enabled":true,"priority":100,
           "match":{"signal":"error","job_not_pattern":"llm-plan-demo"},
           "steps":[…], "source":"file", "version":2, "updated_at":"…"}],
 "registry_dir":"/usr/local/lib/python3.12/site-packages/iqe_orchestrator/common/data/workflows",
 "mode_rules":{"monitor":["scan"],"triage":["classify"],"reviewer":["gate1","gate2","gate3"],
               "remediation":["fix"],"reproduction":["evidence","verify"],
               "regression":["check","bisect"],"ticketing":["create"],"reporting":["subtask","daily"]},
 "path_matrix":{"s1_observe_only":["triage:classify","reporting:subtask"], … 共 5 条}}
```

| 字段 | 说明 |
|---|---|
| `items` | **来自 DB**（启动时从 YAML 灌入，[app.py:104-115](../../orchestrator/src/iqe_orchestrator/app.py#L104)），不是直接读文件 |
| `registry_dir` | 镜像内**只读**路径，前端别当可编辑路径展示 |
| `mode_rules` | 8 stage × 12 mode 的权威表 |
| `path_matrix` | 5 条参考路径（与 3 个 workflow 是"文档级"对应，**非一一对应**） |

> 🗑️ [09 方案](../architecture/09-编排层节点元数据化与热更新方案.md) 落地后，`mode_rules` 的读取源从 Python 常量改为 JSON，且会出现 `/api/admin/nodes` 一族编辑接口 → 届时本接口 ♻️ COMPAT（字段不变，来源变）。

### `GET /api/agents/contracts`

`since v1.1.0` · 前端在用：[client.ts:89](../../web-ui/src/api/client.ts#L89) → AgentSettingsPage

12 个 agent 的输入 / 输出契约。**字段表不是手写的**，由三处真源合流
（[agents_catalog.py](../../orchestrator/src/iqe_orchestrator/agents_catalog.py)）：

| 来源 | 提供什么 |
|---|---|
| `common/data/schemas/stage-contracts.json` | 字段名、类型、必填、枚举、是否可空（与执行期 `_check_output` 同口径） |
| `common/data/schemas/nodes.json` 的 `input.fields` | 输入字段**从哪来**（`state` / `observation` / `latest_output` / `db_evidence_count` / `const`） |
| `agents_catalog.AGENT_SPECS` | 图上编号（1、2、3、4a…9）、英文职能名、三条职责、泳道、图标 |

```jsonc
{"version":"v1.1.0","count":12,"config_kind":"agent_contracts","storage":"config_revisions",
 "items":[{"order":"1","key":"monitor.scan","mode_key":"monitor.scan","agent":"monitor","mode":"scan",
           "name":"Monitor Agent","label":"扫描监视","role":"Failure Detection & Alerting",
           "icon":"gauge","lane":"entry","summary":"…","duties":["…","…","…"],
           "source":"01-monitor",
           "input":{…}, "output":{…},                 // 当前生效内容（已定制优先，否则 demos 样例）
           "sample_input":{…}, "sample_output":{…},   // demos 原始样例，截断到可阅读长度
           "custom_input":null, "custom_output":null, // null = 没定制过
           "required_input":["scan_id","lookback"], "required_output":[…],
           "fields":{"input":[{"name":"lookback","type":"string","required":true,"nullable":false,
                               "source":"const","source_label":"常量","const":"15m"}],
                     "output":[…]},
           "contract":{"version":"2026.11.29.101500","digest":"9f2c1a7b03de","level":"compatible"},
           "source_kind":"default","updated_at":null}, …]}
```

| 字段 | 说明 |
|---|---|
| `storage` | `config_revisions` = 能写；`none` = 没连库，页面只读（默认值照常返回） |
| `items[].key` | **唯一权威 mode 键**（`agent.mode`），前端别自造别名 |
| `fields[].source` | `scheduler` 仅 `monitor.scan`（ScanRunner 直接构造入参）；`unused` = nodes.json 没声明该字段；`agent` = 输出侧 |
| `contract` | 该 mode 的契约账本版本 + 指纹，见 [10-契约版本账本](../architecture/10-前端编排驱动执行与路由DSL规划.md) |

### `PUT /api/agents/contracts/{mode_key}/{direction}`

`since v1.1.0` · 前端在用：[client.ts:97](../../web-ui/src/api/client.ts#L97) → AgentSettingsPage

- `direction` ∈ `input` / `output`；body `{"content":{…},"note":"变更说明"}`
- 先按契约校验，**未知字段 / 类型不符 / 枚举越界 / 必填缺失 → 422**：
  `{"ok":false,"errors":[{"path":"$.lookback","message":"类型应为 string"}]}`
- 校验过后没连库 → `503 db_not_ready`
- 成功：`{"ok":true,"mode_key":"…","direction":"input","updated_at":"…","version":"2026.11.29.101500","sha256":"…"}`

写入 `config_revisions`（`kind=agent_contracts`，单世代 published）：`doc={"overrides":{mode_key:{"input":{…},"output":{…},"updated_at":"…"}}}`，
用行锁读改写合并，两个人改不同 agent 不会互相覆盖。版本号由 `contract_versions.now_version()` 生成，人不填。

### `POST /api/agents/contracts/validate`

`since v1.1.0` · 前端在用：[client.ts:105](../../web-ui/src/api/client.ts#L105) → AgentSettingsPage

校验但不落库，body `{"mode_key":"reviewer.gate1","direction":"output","content":{…}}`，
返回 `{"ok":true,"errors":[]}`。用于"保存前先看服务端怎么说"，口径与 PUT 完全一致。

### `GET /api/workflows/modes`

`since v1.1.0` · 前端在用：[client.ts:111](../../web-ui/src/api/client.ts#L111) → WorkflowPage

画布左栏 palette + 内置默认流程，一次请求拿齐：

```jsonc
{"version":"v1.1.0","count":12,
 "items":[{"mode_key":"reviewer.gate1","agent":"reviewer","mode":"gate1","name":"Reviewer Agent",
           "label":"闸门 1","role":"Quality Gate 1 Approve Path","order":"3","icon":"shield-check",
           "lane":"shared","summary":"…","duties":[…],
           "output_fields":[{"name":"decision","type":"string","enum":["internal","external","none"]}, …],
           "branch_hints":[{"field":"decision","op":"==","value":"internal"}, …],
           "required_input":["task_id","evidence_count"]}],
 "default_flow":{"key":"default","title":"默认编排：12 agent · 两分支三闸门","version":1,
                 "source":"builtin","nodes":[…],"edges":[…],"notes":[…]}}
```

`branch_hints` 只在字段真存在于该 mode 输出契约时才给（被过滤掉就不给，宁缺勿错）。
`default_flow` 的节点是 `{id,mode,x,y,branches[{id,field,op,value,fallback}]}`，
边是 `{id,from,branch,to}`；`decision=none` 与闸门未批准**不连线**，那是人工介入口。

### `GET /api/workflows/drafts/{key}`

`since v1.1.0` · 前端在用：[client.ts:113](../../web-ui/src/api/client.ts#L113) → WorkflowPage

`key=default` 返回内置流程（`source:"builtin"`，只读、不在库里）；其它 key 从
`config_revisions`（`kind=workflow_drafts`，多档并存）取，返回 `source:"db"` + `saved_at`。
没有 → `404 draft_not_found`；没连库（非 default）→ 同样 404，前端回落到内置流程。

### `PUT /api/workflows/drafts/{key}`

`since v1.1.0` · 前端在用：[client.ts:113](../../web-ui/src/api/client.ts#L113) → WorkflowPage

body `{"title":"…","nodes":[…],"edges":[…]}`
（节点用 `mode` 字段，与 GET 对称）。服务端**重新校验**，不信前端已校验的结论：

| 错误 | 触发 |
|---|---|
| 422 | 空草稿、节点 id 重复、`mode` 不在 12 个 mode 里、分支 id 重复、非 fallback 分支的 `field` 不是该 mode 的真实输出字段、边引用不存在的节点/分支、一个分支两条出线、有环 |
| 403 | `key=default`（内置流程只读） |
| 503 | 校验过后没连库 |

成功：`{"ok":true,"key":"draft","sha256":"…","draft":{…}}`。

### `POST /api/workflows/drafts/{key}/publish`

`since v1.3.0` · 前端在用：[client.ts:203](../../web-ui/src/api/client.ts#L203) → WorkflowPage（发布按钮）

把已保存的草稿编译成执行版本并**立即生效**（发布即接管，无中间审核态）。编译链：UI 草稿 → `canvas_from_draft`（边路由折进分支：`kind:"jump"` 边 → `jump_to`，普通边 → `to`，无出线分支 → `end`）→ 全量计划校验（V0–V12；画布口径豁免 V4/V9，见 [10 篇 §14.3](../architecture/10-前端编排驱动执行与路由DSL规划.md)）。

body 可选 `{"note":"…","actor":"…"}`；缺省 note 为 `publish@{时间戳}`。

成功 200：

```json
{"ok":true,"version":3,"version_name":"v20261207-183012-3","sha256":"…","step_count":12,"active":true}
```

| 错误 | 触发 |
|---|---|
| 422 | `{"ok":false,"errors":[{"path":"$.canvas…","message":…},{"path":"$.plan…","message":…}]}`：画布结构违规（多入口/不可达/终态不合规/字段不在白名单）或计划校验违规 |
| 404 | 草稿不存在（`draft_not_found`；`default` 内置流程可直接发布等价基线） |
| 503 | 没连库 |

发布同时把该 key 旧的 active 版本置 `retired`。版本名格式 `v{YYYYMMDD-HHMMSS}-{version}`，全局不重复。

### `GET /api/workflows/versions`

`since v1.3.0` · 前端在用：[client.ts:207](../../web-ui/src/api/client.ts#L207) → WorkflowPage（版本抽屉）

成功 200：`{"key":"orchestration","takeover":true,"items":[{"version":3,"status":"published","active":true,"title":"…","sha256":"…","note":"…","step_count":12}, …]}`（新→旧；`takeover` = `CI_CANVAS_TAKEOVER` 开关）。503 = 没连库。

### `POST /api/workflows/versions/{version}/activate`

`since v1.3.0` · 前端在用：[client.ts:209](../../web-ui/src/api/client.ts#L209) → WorkflowPage（回滚）

把指定历史版本设为 active（原 active 自动 `retired`）。成功 200 `{"ok":true,"version":2}`；404 = 版本不存在；503 = 没连库。进行中任务不受影响（各跑各钉住的版本），**之后**新建/重放的任务改钉新版本。

### `POST /api/workflows/deactivate`

`since v1.3.0` · 前端在用：[client.ts:214](../../web-ui/src/api/client.ts#L214) → WorkflowPage（撤下接管）

成功 200 `{"ok":true,"retired_version":3}`：active 版本退役，之后新任务回落 registry/内置链路。404 = 当前没有 active；503 = 没连库。

### `GET /api/workflows/active`

`since v1.3.0` · 前端在用：[client.ts:219](../../web-ui/src/api/client.ts#L219) → WorkflowPage（徽标）；大屏走 `snapshot.workflow` 段不重复拉

成功 200：`{"takeover":true,"key":"orchestration","version":3,"sha256":"…","title":"…","step_count":12,"published_at":"…"}`；没有生效版本时 `version/sha256/…` 为 null。503 = 没连库。

### `POST /api/workflows/{key}/run`

`since v1.1.0` · 手工/排障用（前端未调用）

手动在计划层起跑一条 workflow：body `{"signal":"none|error","start_step":"…","task_id":"…"}`。画布接管开启时，`key=orchestration` 的触发按当下 active 画布版本钉住（与自动链路同一口径）。响应含 `task_id/dispatch_task_id`；503 = 引擎未就绪；422 = signal 非法。

### `GET /api/stats`

`since v1.0.0` · 前端在用：[client.ts:54](../../web-ui/src/api/client.ts#L54) → HealthPage

8 组分组计数 + 计数器原文：

| 段 | 每项字段 |
|---|---|
| `tasks` | `status` `signal` `plan_source` `n` |
| `stages` | `stage` `status` `n` `avg_ms`(float，可为 null) |
| `tickets` | `ticket_status` `n` |
| `reviews` | `gate` `verdict` `n` |
| `remediations` | `change_type` `n` |
| `regressions` | `mode` `is_regression` `n` |
| `kb_entries` | `kind` `n` |
| `plans` | `source` `degraded` `n` |
| `counters` | **字符串**，`/metrics` 全文（⚠️ 嵌在 JSON 里，体积随指标数增长） |

### `GET /api/totals`

`since v1.0.0` · 前端在用：[client.ts:53](../../web-ui/src/api/client.ts#L53) → OverviewPage

```json
{"cases":684,"tasks":684,"stage_runs":3527,"plans":648,"evidence":6430,"dlq":9,
 "e2e_avg_ms":41213,"e2e_n":402}
```

5 个全表 `count(*)` + 端到端时延两项，无缓存。

> ⚠️ `cases` 与 `tasks` **同值**：数据源已经是只有一级的 `tasks` 表，`cases` 这个键名是为了不打断大屏/老前端而保留的**历史别名**
> （[app.py:1387-1391](../../orchestrator/src/iqe_orchestrator/app.py#L1387) 的注释写明了这一点）。新代码请读 `tasks`，别拿 `cases` 当"还有一张案件表"的证据。
> `e2e_avg_ms` 只统计 `closed` / `closed_rejected`（`blocked` 停在门口，算进去会把"系统跑多久"变成"人多久回来"）；
> 没有关单任务时是 `null` 而不是 0，大屏要把"还没数据"和"快到 0 毫秒"分开显示。

### `GET /api/dlq`

`since v1.0.0` · 前端在用：[client.ts:120](../../web-ui/src/api/client.ts#L120) → HealthPage

`?limit=`（默认 20）。**只 select 7 列**（[app.py:966-972](../../orchestrator/src/iqe_orchestrator/app.py#L966)）：

| 字段 | 说明 |
|---|---|
| `id` `stage` `idempotency_key` `task_id` `reason` `created_at` | `task_id` 是 v2 收敛后的列名（007 之前这张表的这一列叫历史列名 `subtask_id`）；legacy 行可能为 `null` |
| `body` | **`left(body,600)`** 截断的信封 JSON 文本，前端要 `try { JSON.parse }` |

表里还有 `original_routing_key`、`redelivered` 两列**不返回**。
`reason` 常见值：`envelope_invalid`、`expired`、`contract_violation: …`（旧形状在途消息）、
`orchestrator_task_mismatch: …` / `missing_orchestrator`（`v2.0.0` 批次 wire 硬类，CHANGELOG B13）、
`consumer_rejected`，以及 x-death 原因。
**Agent 入参违约的真实原因只能在这里看到**（编排侧只会显示 `timeout`）。

### `POST /api/ops/inject`

`since v1.0.0` · 前端未调用（演示/测试用）

| 字段 | 类型 | 默认 |
|---|---|---|
| `kind` | string **必填** | — `bad_command` \| `bad_payload` \| `duplicate_command`（三种去向不同：无绑定的 mode → broker 退回生产者 `unroutable_command`；`bad_payload` 在 `v2.0.0` 批次改投「`orchestrator.task_id` 故意不一致的两段式」→ agent 硬拒收进 `q.dlq` `orchestrator_task_mismatch`——入参业务字段 advisory 化之后，空 input 不再进死信（CHANGELOG B13）；真 mode + 同键投多次演幂等） |
| `stage` / `mode` | string | `triage` / `classify` |
| `task_id` | string\|null | `null` → 自动生成 `inject-<ulid 前 12 位>`（v2 起注入也必须带任务标识，否则消息进死信） |
| `step_id` / `attempt` | string / int | `x1` / `1` |
| `publish_times` | int | 2（`duplicate_command` 时才生效） |

内部 `sleep(2.5)` 后回查 DB，返回：

```json
{"status":"published","idempotency_key":"inject-01M8A3K7:x1:1","task_id":"inject-01M8A3K7",
 "published":2,"evidence_rows":1,"dlq_rows":1}
```

> `bad_command` 走 broker Basic.Return 时返回的是 `{"status":"unroutable","published":0,"routing_key":…,"mode_key":…,"reason":…}`，
> 也是 **200**（这条接口本来就是「故意投坏消息」）。前端按 `status` 分支，不要按 HTTP 码判断"注入成功"。

> ⚠️ 会**真实往总线发消息**，别在生产任务台账旁随手点。缺 `kind` → 422。

---

## 7. 页面与静态资源

| 路径 | 行为 |
|---|---|
| `GET /` | **302** → `/ui/`（无 body）。书签/外部链接都靠它。镜像内 `web-ui/dist` 缺失时，这条被换成 **503** 纯文本「web-ui 未构建」（`web.py:77-82`）——两者互斥、代码里各注册一次 `GET /`，所以 `grep` 会看到两条 |
| `GET /ui/` | Vue SPA `index.html`（`<div id="app">` + `/ui/assets/index-*.js`） |
| `GET /ui/tasks/{task_id}`、`/ui/plans`、`/ui/health` | 深链可用，回落到 `index.html`（旧书签 `/ui/cases/{id}` 由 SPA 路由回落，`web-ui/src/router.ts:15-18`） |
| `GET /bigscreen3d` | **302** → `/bigscreen3d/`（`include_in_schema=False`，纯页面入口，所以不在 §2 索引表里） |
| `GET /bigscreen3d/`、`/bigscreen3d/js/*.js` | 3D 大屏静态资源（仓库根 `bigscreen3d/`，与 IQE 同源，无需再配一个域）。查找顺序 `IQE_BIGSCREEN_DIR` → `<cwd>/bigscreen3d` → 包内 `iqe_orchestrator/bigscreen_dist`；目录不存在时**整条不挂载**，打不开就是 404，不会拿 SPA 兜底 |
| `GET /docs` | Swagger UI（FastAPI 默认；`/openapi.json` 现在 43 个 path） |
| `GET /openapi.json` | 机器可读 schema，`components.schemas` = `ScanRequest` `DailyRequest` `InjectRequest` `InspectionPlanRequest` `InspectionPlanPatch` `MockSendRequest` `AgentContractBody` `AgentContractValidateBody` `WorkflowDraftBody` `BusAgentPatch` `HTTPValidationError` `ValidationError` |
| `GET /redoc` | ReDoc |

> 📌 OpenAPI 里**只有请求模型，响应全是 `200` 无 schema**（后端没写 `response_model`）。所以 `/openapi.json` **不足以**生成前端类型，`web-ui/src/api/types.ts` 仍需手写或由本文档驱动。

---

## 8. 变更流程

### 8.1 后端改了接口必须做四件事

1. 改 [CHANGELOG.md](CHANGELOG.md)：加一条，选标记（🆕/♻️/⚠️/🗑️/❌/📝），**写清"前端动作"**。
2. 本文对应条目：改字段表，并在标记列追加 `⚠️ vY：…`（`since vX` 保留不动）。
3. 端点有增删 → 同步 §2 索引表（新增行给 `vX.Y.0` 标记，删除的行**保留**并把标记改成 ❌）。
4. 跑审计，通过后刷新基线：

```bash
make api-audit                       # 离线，只检查不改文件（提交前跑）
make api-audit-live ORCH_BASE=http://172.31.1.15:30099   # 另比对线上是否滞后
make api-audit-update                # 变更已被前端吸收，刷新 openapi.snapshot.json
```

工具 [tools/api_doc_audit.py](../../tools/api_doc_audit.py) 只用标准库，比对四方：**代码（ast 扫装饰器）· 文档 · 前端源码 · 线上 OpenAPI**。

| 检查 | 含义 | 级别 |
|---|---|---|
| `UNDOC` | 代码里有路由，文档正文没写 | 待办（退出 1） |
| `GONE` | 文档登记了，代码里已无此路由 | 待办 |
| `INDEX` | 索引表与正文条目对不上（**前端只看索引表**） | 待办 |
| `UI-CALL` | `web-ui/src` 里调了、文档未登记的路径（含绕过 `client.ts` 的裸 fetch） | 待办 |
| `UI-DEAD` | 文档标 ✅ 但源码里只剩 `<a href>` 外链或已无调用 | 待办 |
| `⚠️ BREAKING` | 快照对比：路径消失、参数消失、必填参数新增 | 待办 |
| `🆕 ADDED` / `♻️ COMPAT` | 快照对比：路径/可选参数新增、请求体字段增减 | 待办（要求你确认已写进 CHANGELOG） |
| `VERSION` | README / CHANGELOG / 快照三处 `API_VERSION` 不一致 | 待办 |
| `DRIFT` | 代码有、线上没有（镜像滞后）；线上有、代码没有（线上领先，更危险） | 提示 / 待办 |
| `OFFLINE` | 没带 `--live`，本次只做路径级 diff 的声明 | 提示 |

两个已知边界，别把工具的沉默当成安全：

* **响应字段变动扫不到**（后端没写 `response_model`，OpenAPI 里响应无 schema）——这类 BREAKING **只能靠人工在 CHANGELOG 标注**，也是本文存在的首要理由。
* 路径比较会把 `{task_id}` 与前端 `${encodeURIComponent(id)}` 归一为 `{}`；`${q(...)}` 视为 query 丢弃。写法偏离这两类的调用点可能扫不到。

### 8.2 版本递增规则

| 变更 | 版本 |
|---|---|
| 任一 ⚠️ BREAKING | MAJOR |
| 任一 🆕 ADDED（含新增可选字段） | MINOR |
| 只有 📝 DOCS / 文案修正 | PATCH |

版本号写三处且必须一致：本文顶部、`CHANGELOG.md` 顶部、`openapi.snapshot.json` 的 `x_api_version`。

### 8.3 跳过审计的后果

审计是**提示性门禁，不会自动改代码**。跳过的直接后果是本文与现实不符，下一个前端同事照本文写就错——本项目已发生过：07 文档初稿 3 个指标名张冠李戴、根路径与端口写错、`evidence` 被写成"附件下载"。

---

## 9. 前端需防御的 8 个契约现实

按踩坑概率排序，全部有代码或实抓依据：

| # | 现实 | 依据 | 建议 |
|---|---|---|---|
| 1 | `POST /api/scan`、`POST /api/report/daily` 失败也返回 **200**（`status:"blocked"`） | [scan.py:60-64](../../orchestrator/src/iqe_orchestrator/scan.py#L60) | 判 `body.status`，别只判 HTTP 码 |
| 2 | `progress` blob 的键集**在运行中与完成后不同** | [graph.py:700](../../orchestrator/src/iqe_orchestrator/graph.py#L700) vs [:241](../../orchestrator/src/iqe_orchestrator/graph.py#L241) | 类型按并集写、字段全可空 |
| 3 | 列表接口的 `stage_count`/`last_at` 在详情接口里没有 | [db.py:231-262](../../orchestrator/src/iqe_orchestrator/common/db.py#L231) | 两个 `TaskRow` 类型分开 |
| 4 | `limit=-1` → **500 纯文本** | 线上实抓 | 前端夹住 `1..200` |
| 5 | 时间格式 `+00:00` 与 `Z` 混用 | §1.4 | 统一转 `Date` 再比较 |
| 6 | `evidence` 只有 `excerpt`（≤400 字符），无 `body` | [db.py:128](../../orchestrator/src/iqe_orchestrator/common/db.py#L128) | 文案写"节选" |
| 7 | `plan_file_missing` 是预期内的（emptyDir 重建） | [20-orchestrator.yaml](../../deploy/k8s/20-orchestrator.yaml) | 兜底文案 |
| 8 | `detail` 有 string / array 两种，且有一个中文 | §1.3 | 保留 `typeof` 判断 |

---

## 10. 巡检计划与 Jenkins（v1.2.0）

**巡检是什么**：到点由编排层把一条 `monitor.scan` 命令投进 `q.agent.monitor.scan`，Monitor 去 Jenkins **只读**地拉构建结果，
把失败变成观察项、够格的开成 task。整条链路没有任何触发构建、改 Jenkins 配置的接口。

| 事实 | 出处 / 取值 |
|---|---|
| 计划表 / 执行台账 | PG `inspection_plans`（软删：DELETE 直接删行）+ `inspection_execs`（每轮一行，open → close） |
| 到期判定 | `enabled = true` **且** `next_run_at <= now()`；`enabled=false` 时 `next_run_at` 恒为 `null` |
| 调度循环 | `INSPECTION_TICK_S` 秒一轮（实测环境 15），一轮最多 `INSPECTION_MAX_PER_TICK` 条（实测 5） |
| 上一轮还没回来 | 该计划本 tick 跳过，`next_run_at` 往后推 120 秒（`inspection_skipped_overlap`），不堆命令 |
| Jenkins 地址 | 环境变量 `JENKINS_URL`；没配就跑夹具（mock），且**计划类巡检会明确 blocked**，不会拿夹具冒充真实结果 |

### 10.1 计划对象（下面所有计划接口的返回体都是它）

```jsonc
{"plan_id":"01M8RY9MM9PYK5SHCCST8S95BV","name":"文档示例-临时",
 "pipelines":["iqe-agent-orchestrator_build-image"],
 "strategy":"interval","params":{"interval_s":3600},"strategy_text":"每 1 小时一轮",
 "lookback":"168h","scenario":null,"enabled":false,
 "next_run_at":null,"last_run_at":null,"last_scan_id":null,"last_error":null,
 "run_count":0,"created_at":"2026-12-01T13:56:49.417626+00:00"}
```

| 字段 | 说明 |
|---|---|
| `strategy_text` | 后端算好的人话（"每天 08:30（Asia/Shanghai）"），列表页直接用，别自己拼 |
| `params` | 已补默认：`daily`/`cron`/`at` 一定带 `tz`（缺省取 `REPORT_TZ`） |
| `next_run_at` | `null` = 不会自动跑（未启用 / `once`·`at` 已跑完 / 还没排上） |
| `last_error` | 上一轮的失败原因（`{"code":…,"detail":…}`），正常为 `null` |
| `run_count` | 含人工触发的累计轮次 |

### 10.2 五种策略与 `params`（每种只认自己那几个键）

| `strategy` | `params` | 语义 | 自动跑完之后的 `next_run_at` |
|---|---|---|---|
| `once` | 不接受任何键 | 一创建就到期（`next_run_at` = 当下） | `null`（不会再自动跑） |
| `at` | `{"at":"2026-12-02T09:00","tz"?}` | 指定时刻跑一次；**时刻已过 → 422** | `null` |
| `interval` | `{"interval_s":3600}` | 30 秒 ≤ N ≤ 30 天 | 本轮完成时刻 + N |
| `daily` | `{"daily_at":"08:30","tz"?}` | 每天本地时刻；已过就顺延一天 | +1 天 |
| `cron` | `{"cron":"30 8 * * 1-5","tz"?}` | 自研 5 段 cron（`*` `*/n` `a-b` `a,b`，**不支持** `@daily` 这类别名；日与周都限定时按标准 cron「满足其一」） | 往后 400 天内下一个匹配 |

- `params` 传了策略不认的键 → **422**（`策略 once 不接受 params 里的 ['cron']（可用：无）`）。
  这条是故意的：静默忽略等于"存下来了但不生效"，是最难查的一类坑。
- `lookback` 形如 `15m` / `1h` / `24h` / `168h`（`^(\d{1,4})([smhd])$`），上限 **168 小时**——按秒换算后比较，所以 `8d` 也挡得住。
- `pipelines` 1~20 条、单条 ≤128 字且不含换行；空白项会被去掉，去完为空照样 422。

422 的 `detail` 是**中文句子**（不是 FastAPI 默认的 `loc/msg/type` 数组），实测样本：

| 触发 | `detail` |
|---|---|
| `strategy:"nope"` | `不认识的策略 'nope'（可用：once / at / interval / daily / cron）` |
| `interval` 少给 `interval_s` | `策略 interval 必须给 params.interval_s` |
| `interval_s: 5` | `interval_s 要在 30 到 2592000 秒之间` |
| `at` 给了过去的时刻 | `指定时刻 2020-01-01T08:00 已经过去或无法解析，请选一个未来时刻（要立刻巡检就用策略 once）` |
| `cron` 段数不对 | `cron 需要 5 段（分 时 日 月 周），收到 4 段：'30 8 * *'` |
| 选 21 条 pipeline | `一条计划最多 20 个 pipeline（Monitor 契约上限）` |
| `lookback:"200h"` | `lookback 最多 168h（一周），收到 200h，再长请先改成按天巡检` |
| `params.tz` 乱填 | `params.tz 不是可用的时区名：Mars/City（…）` |

### `GET /api/inspections`

`since v1.2.0` · 前端在用：[client.ts:65](../../web-ui/src/api/client.ts#L65) → InspectionsPage

- 查询参数 `limit`（默认 50）。这里**不查 Jenkins 可达性**（列表要便宜），可达性看 `/api/jenkins/status`。

```jsonc
{"items":[/* 计划对象，见 10.1 */],
 "strategies":["once","at","interval","daily","cron"],   // 前端渲染下拉，别自己写死
 "inspection_tick_s":15,                                  // 调度粒度，用于「多久之内会看到第一次」文案
 "scheduler_enabled":true}                                // false = 只存不跑，页面要显式告警
```

### `POST /api/inspections`

`since v1.2.0` · 前端在用：[client.ts:67](../../web-ui/src/api/client.ts#L67) → InspectionsPage

- body 就是 10.1 里除 `plan_id`/`strategy_text`/时间戳外的字段：
  `{"name","pipelines","strategy","params"?,"lookback"="24h","scenario"?,"enabled"=true}`
- 成功 **201** + 计划对象；`StrategyError` → **422**（中文 `detail`，见 10.2）。
- `enabled:false` 创建出来的计划 `next_run_at` 是 `null` —— 想「先存着不跑」就这么用，别用 `once` + 手动停。

### `PUT /api/inspections/{plan_id}`

`since v1.2.0` · 前端在用：[client.ts:69](../../web-ui/src/api/client.ts#L69) → InspectionsPage

- **只改传上来的字段**（后端按 `model_fields_set` 判断，不是「null 就不改」）；启停就是 `{"enabled":true}`。
- 空 body / 全是未声明字段 → **422** `{"detail":"没有任何要改的字段"}`；不存在 → **404** `{"detail":"没有这条巡检计划：…"}`。
- `strategy` / `params` / `enabled` 任一变了 → **重新排期**（否则"每 1 小时"改成"每天 09:30"之后旧时刻还会照老策略触发一次）；
  只改 `name` / `pipelines` / `lookback` 不动 `next_run_at`。

```jsonc
// PUT {"enabled":true,"strategy":"interval","params":{"interval_s":7200}} 之后
{"plan_id":"01M8RY9MM9PYK5SHCCST8S95BV","strategy_text":"每 2 小时一轮","enabled":true,
 "next_run_at":"2026-12-01T15:56:52.631863+00:00","last_run_at":"2026-12-01T13:56:52.628204+00:00",
 "last_scan_id":"01M8RY9MMCGK8A2G85HV31CQCV","run_count":1, "…":"…"}
```

### `DELETE /api/inspections/{plan_id}`

`since v1.2.0` · 前端在用：[client.ts:74](../../web-ui/src/api/client.ts#L74) → InspectionsPage

- 成功 `{"deleted":"01M8RY9MM…"}`；再删一次 **404** `{"detail":"没有这条巡检计划：…"}`。
- 删计划**不会**删已产生的 case 与执行台账（台账是按 `plan_id` 记的历史）。

### `POST /api/inspections/{plan_id}/run`

`since v1.2.0` · 前端在用：[client.ts:78](../../web-ui/src/api/client.ts#L78) → InspectionsPage

- 查询参数 `wait`：`false`（默认）等这一**轮扫描**回来就返回；`true` 等这一轮开出来的**案件全部跑完**，慢但拿到的 `counts` 是终值。
- **不挪**计划自己的 `next_run_at`（按点跑的是策略，不是这个按钮）；`run_count` 照加。
- 真实 Jenkins 一轮实测 **3.2 秒**（`lookback=168h`、1 条 pipeline）；`wait=true` 且案件多时会到几十秒，按钮要 disable。

```jsonc
// 200 —— 本轮台账 + Monitor 的计数（真实 Jenkins，plan 选了 1 条 pipeline，lookback=168h）
{"exec_id":"01M8RY9MMCGK8A2G85HV31CQCT","scan_id":"01M8RY9MMCGK8A2G85HV31CQCV","status":"done",
 "counts":{"dispatches":1,"observed":9,"promoted":2,"suppressed":2,"tasks_created":7,
           "errors_promoted":2,"observed_only":5,"plan_id":"01M8RY9MM9PYK5SHCCST8S95BV"},
 "error":null}
```

| `counts` 键 | 含义 |
|---|---|
| `dispatches` | 这一轮向 monitor 下发了几次（一次巡检通常 1 次） |
| `observed` | Monitor 在这一轮里看到的构建数 |
| `promoted` / `suppressed` | 升级为观察项 / 判为噪声压掉的 |
| `tasks_created` | 真的开出来的 task 数（同一失败签名在窗口内只开一代，所以会小于 `promoted`）。旧文档里的 `cases_created` 已废弃 |
| `errors_promoted` / `observed_only` | 其中 error 信号数 / 只记录不开案的 |
| `plan_id` | 计划触发时带上（手动 `POST …/run` 也有） |

- 拿不到 Jenkins 时 `status:"blocked"` + `error.code ∈ jenkins_not_configured / jenkins_auth / jenkins_not_found / jenkins_unreachable / jenkins_bad_response / jenkins_no_pipeline_readable`，
  HTTP **仍是 200**：前端必须判 `body.status`（呼应 §9 第 1 条）。blocked 不会打断调度循环。

### `GET /api/inspections/{plan_id}/execs`

`since v1.2.0` · 前端在用：[client.ts:83](../../web-ui/src/api/client.ts#L83) → InspectionsPage

- `limit` 默认 20。`{"items":[…执行行…]}`，行形状见下面 `GET /api/inspection-executions`。

### `GET /api/inspection-executions`

`since v1.2.0` · 前端在用：[client.ts:86](../../web-ui/src/api/client.ts#L86) → InspectionsPage（页面下方"最近执行"）

- `limit` 默认 30，跨计划。倒序，最新在前。

```jsonc
{"items":[{"exec_id":"01M8RY9MM…","plan_id":"01M8RY9MM…","scan_id":"01M8RY9MM…",
  "fire_reason":"manual",                     // schedule=到点自动 / manual=点了「立即执行」
  "pipelines":["iqe-agent-orchestrator_build-image"],
  "status":"done",                            // done / blocked / running（open 未 close）
  "counts":{"dispatches":1,"observed":9,"promoted":2,"suppressed":2,"tasks_created":7,
            "observed_only":5,"errors_promoted":2,"plan_id":"01M8RY9MM…"},
  "error":null,
  "started_at":"2026-12-01T13:56:49.421008+00:00",
  "finished_at":"2026-12-01T13:56:52.627397+00:00"}]}
```

### `GET /api/jenkins/status`

`since v1.2.0` · 前端在用：[client.ts:87](../../web-ui/src/api/client.ts#L87) → InspectionsPage / SettingsPage

- 无参数。**读不到就说读不到**，不拿夹具冒充：`configured=false` 表示没配 `JENKINS_URL`，`reachable=false` 表示配了但连不上。
- `server` 是 `redacted_url()` 的结果，**永不含** `user:token`。

```jsonc
{"configured":true,"reachable":true,"jobs":45,"jenkins_version":null,
 "server":"http://172.31.0.3:30080","detail":"45 条 pipeline 可读"}
```

### `GET /api/jenkins/pipelines`

`since v1.2.0` · 前端在用：[client.ts:89](../../web-ui/src/api/client.ts#L89) → InspectionsPage（建计划选 pipeline）

- `limit` 默认 300，服务端夹到 `1..300`。
- **失败也回 200**，把原因原样交给页面显示：`{"ok":false,"code":"unreachable","detail":"…","items":[],"server":"…"}`。
  前端按 `ok` 分支，不要按 HTTP 码。

```jsonc
{"ok":true,"items":[{"name":"Agent_Infra/ai-on-local-gpu-tests","color":"yellow",
  "url":"http://172.31.0.3:30080/job/Agent_Infra/job/ai-on-local-gpu-tests/","kind":"job"}],
 "server":"http://172.31.0.3:30080","configured":true}
```

| `color` | 含义（Jenkins 原值，别只判 `red`/`blue`） |
|---|---|
| `blue` / `blue_anime` | 最近一次成功 / 正在跑 |
| `red` / `red_anime` | 最近一次失败 / 正在跑 |
| `notbuilt` / `disabled` / `aborted` / `yellow` | 没构建过 / 已禁用 / 中止 / 不稳定（unstable） |

### Jenkins 环境（巡检三层第一层，路由在 `jenkins_env_api.py`，`include_router` 挂载）

`since v1.4.0` · 前端在用：[client.ts:106-118](../../web-ui/src/api/client.ts#L106) → Agent settings/巡检的环境子表单

环境 = 一组 Jenkins 地址 + 凭据（user/token 落库）。**token 永不回显**：所有响应只给
`has_token`；更新时 `token` 留空/缺省 = 保留原值。`base_url` 拒绝内嵌凭据
（`http://user:pass@host` 一律 422），凭据只走 user/token 字段。

| 端点 | 成功 | 失败 |
|---|---|---|
| `GET /api/jenkins/envs` | 200 `{"items":[env]}` | — |
| `POST /api/jenkins/envs` | 201 env | name 空 / base_url 非法 422；同名 409 |
| `PUT /api/jenkins/envs/{env_id}` | 200 env（PUT 增量，只改出现的字段） | 不存在 404；同名 409；非法 422 |
| `DELETE /api/jenkins/envs/{env_id}` | 200 `{"deleted"}` | 不存在 404；被巡检计划引用 409（回执列出引用计划） |
| `POST /api/jenkins/envs/{env_id}/test` | 200 `{"ok":true,"jobs":N,"names":[…]}`（拉 job 树数 job，folder 展开两层） | 404；连不通/认证失败**仍 200** `{"ok":false,"jobs":0,"names":[],"error":"人话原因"}` |

env 形状：`{"env_id","name","base_url","user","has_token","created_at","updated_at"}`。

---

## 11. 消息总线、调试投递与大屏（v1.2.0）

拆分之后 **12 个 mode 各自一收一发两条队列**：收 `q.agent.<stage>.<mode>`（绑 `ci.cmd` + `ci.cmd.<stage>.<mode>`），
发 `q.reply.<stage>.<mode>`（绑 `ci.result`）。所以这里的"一个 agent"指的是**一条边界**，`key` 就是 `stage.mode`。
权威配置源 `orchestrator/src/iqe_orchestrator/common/data/bus-queues.json`，页面改出来的覆盖层写在 `.plans/bus-queues.json`。

### `GET /api/bus/topology`

`since v1.2.0` · 前端在用：[client.ts:176](../../web-ui/src/api/client.ts#L176) → BusPage

- 无参数。交换机 + 12 条边界 + 共享队列的**现值**（broker 实时 + 配置源合并）。

```jsonc
{"vhost":"ci",
 "exchanges":[{"name":"ci.cmd","type":"topic","writers":"ci-orch","consumed_by":"…","exists":true}],  // 4 个
 "agents":[                                    // 12 条边界，一条 mode 一行
   {"stage":"monitor","mode":"scan","mode_key":"monitor.scan",
    "queue":"q.agent.monitor.scan","cmd_queue":"q.agent.monitor.scan",
    "reply_queue":"q.reply.monitor.scan","exchange":"ci.cmd","reply_exchange":"ci.result",
    "binding_key":"ci.cmd.monitor.scan","reply_binding_key":"ci.result.monitor.scan",
    "prefetch":1,"message_ttl_ms":3600000,"dlq_exchange":"ci.dlx","dlq_binding_key":"ci.dlq.monitor.scan",
    "account":"ci_agent_monitor_scan","queue_exists":true,"consumers":1,"messages":0,"unacked":0}],
 "shared_queues":[{"name":"q.dlq","bound_to":"ci.dlx","binding_key":"ci.dlq.#",
                   "ttl_ms":3600000,"max_length":null,"queue_exists":true,"messages":0,"consumers":1}],
 "queues_missing":[],                          // 非空 = broker 少了队列，跑 setup_broker
 "envelope_ttl_ms":900000,
 "source":"rabbitmq-mgmt:实时（http://127.0.0.1:15673 vhost=ci）；配置源：仓库默认值 …bus-queues.json（覆盖文件 …）"}
```

- `source` 是给人看的来源说明字符串：**页面上要显示它**，否则"配置是仓库默认值还是页面改出来的"就分不清了。
- 连不上 broker 时 `exchanges`/`shared_queues` 会退回配置源、`queues_missing` 非空，HTTP 仍 200 —— 判 `queues_missing`，别只判 200。

### `PUT /api/bus/agents/{key}`

`since v1.2.0` · 前端在用：[client.ts:184](../../web-ui/src/api/client.ts#L184) → BusPage

- `key` 两种写法：`reviewer`（该 stage 名下**全部** mode，现在是 3 条）或 `reviewer.gate2`（只动这一条边界）。
  未知 key → **404**，`detail` 里列出全部可用 stage 与 mode。
- 查询参数：`dry_run=true` 只校验并说明会发生什么（不写 broker、不写配置文件）；
  `recreate=true` 才允许"删旧队列再声明"（**会丢弃队列里的消息**）。
- **能改的只有 4 个字段**：`prefetch`、`message_ttl_ms`、`dlq_exchange`、`dlq_binding_key`。
  `queue` / `exchange` / `binding_key` / `account` 是跨团队的合同本身，页面改不了：
  原样回填现值 → 收下但不写；改成别的值（含拆分前的老名字 `q.agent.reviewer`、别的 stage 的队列名）→ **422**。
  要动它们走代码评审 + `setup_broker` 重建。
- 后三个可改字段是队列声明参数：改了必须重建队列才生效，没带 `recreate=true` 时返回 `applied:"pending_recreate"`。
- 校验失败 **422** + `contract_errors`（前端按这个形状显示，FastAPI 默认的 422 被刻意避开了）：

```jsonc
{"detail":"配置不合法","contract_errors":[{"path":"prefetch","message":"prefetch 至少 1；0 或不合法等于不消费。"}]}
```

- 成功响应（三种 `applied`，实测）：

```jsonc
// 没有字段变化：applied=noop，什么都没写
{"stage":"monitor","key":"monitor.scan","mode":"scan","targets":[],"changed":[],
 "restart_required":false,"requires_queue_recreate":false,"broker_error":null,
 "applied":"noop","dry_run":false,"notes":["没有字段变化，未写入任何内容。"],
 "config_path":"/…/.plans/bus-queues.json"}

// dry_run=true 改 prefetch：applied=dry_run
{"key":"monitor.scan","targets":["monitor.scan"],"changed":["prefetch"],
 "restart_required":true,"requires_queue_recreate":false,"applied":"dry_run","dry_run":true,
 "notes":["将改动字段：prefetch（影响 monitor.scan）。",
          "prefetch 是消费者侧参数，broker 上不用动队列。",
          "改完要重启这些 mode 对应的 agent 进程（一个 mode 一个进程）。"]}
```

| `applied` | 含义 |
|---|---|
| `noop` | 没有字段变化，什么都没写 |
| `dry_run` | 只校验，未落地 |
| `config` | 已写配置文件，队列本身不用重建 |
| `pending_recreate` | 改了声明参数但没带 `recreate=true`，**尚未生效** |
| `recreated` | 已删旧队列重建（队列里的消息已丢弃） |
| `broker_error` | 配置写不下去，`broker_error` 里是原因 |

> 📌 `restart_required=true` 的意思是**要重启对应 agent 进程**（`prefetch` 在消费者侧），不是重启编排层。
> 每次成功变更都会进 `bus_config_changes` 审计表（见 `GET /api/bus/changes`）。

### `GET /api/bus/queues`

`since v1.2.0` · 前端未调用（排障 / 大屏用）

- 查询参数 `prefix`（如 `q.agent.`），不传 = 全部。直接读 rabbitmgmt，字段是 broker 原语：

```jsonc
{"vhost":"ci","collected_at":1796133412687,
 "items":[{"name":"q.agent.monitor.scan","state":"running","durable":true,
   "messages":0,"messages_ready":0,"messages_unacknowledged":0,"unacked":0,
   "consumers":1,"consumer_users":["ci_agent_monitor_scan"],"prefetch":1,
   "arguments":{"x-dead-letter-exchange":"ci.dlx","x-dead-letter-routing-key":"ci.dlq.monitor.scan",
                "x-message-ttl":3600000,"x-queue-type":"classic"},
   "bindings":[{"exchange":"ci.cmd","routing_key":"ci.cmd.monitor.scan"},
               {"exchange":"","routing_key":"q.agent.monitor.scan"}],
   "memory_bytes":22192,"deliver":96,"ack":96,"redeliver":0,
   "publish_rate":0.0,"deliver_rate":0.2}]}
```

- ⚠️ 未确认消息的键叫 `messages_unacknowledged`（`unacked` 是后端顺手加的别名），别按 `messages` 判堆积——`messages` 不含已投递未 ack 的部分。

### `GET /api/bus/queues/{queue}/peek`

`since v1.2.0` · 前端未调用（大屏点"收件室"）

- `limit` 1..50。队列不存在 → **404** `{"detail":"没有这条队列：…"}`。
- **诚实性约定（前端必须照 `source` 显示）**：数据来自**编排层内存里投递时登记的信封摘要**，
  不是 broker 里的真实队列内容 —— 只有编排层自己发出的命令在里面，每队列最多留最近 50 条，进程重启即清空。
  之所以不从 mgmt 的 `get` 接口读：那个调用会**真的把消息取走**，等于为了看一眼仪表盘把生产线拨了一下。

```jsonc
{"queue":"q.agent.monitor.scan","source":"orchestrator-memory","collected_at":1796133412688,
 "broker_reachable":true,"total":1,
 "items":[{"ts":1796133409432,"task_id":"task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
           "mode":"monitor.scan","routing_key":"ci.cmd.monitor.scan","kind":"command"}]}
```

### `GET /api/bus/changes`

`since v1.2.0` · 前端未调用（审计页 / 排障）

- 查询参数 `limit`（默认 20）。总线配置的变更流水，`before`/`after` 是整份边界配置，`changed` 只列动过的键。

```jsonc
{"items":[{"id":14,"stage":"monitor","changed":["prefetch"],
  "before":{"queue":"q.agent.monitor","account":"ci_agent_monitor","prefetch":5,"…":"…"},
  "after":{"queue":"q.agent.monitor","account":"ci_agent_monitor","prefetch":1,"…":"…"},
  "note":null,"actor":"web","applied":"config",
  "detail":"配置已写入 /…/.plans/bus-queues.json（version 2026.12.01.030952）。",
  "created_at":"2026-12-01T03:09:51.684935Z"}]}
```

### `GET /api/bigscreen/snapshot`

`since v1.2.0` · 前端未调用（3D 大屏 `bigscreen3d/js/live.js` 首帧 + WS 断线兜底）

- 无参数，一帧全量：12 条边界的现值 + 队列深度 + 统计。字段名与 `WS /ws/bigscreen` 的 `snapshot` 帧**完全一致**。

```jsonc
{"type":"snapshot","ts":1796133412690,"topology_version":"2026.12.01.124225",
 "agents":[{"mode_key":"monitor.scan","agent":"monitor","mode":"scan","label":"扫描监视",
   "order":"1","lane":"entry",
   "queue":"q.agent.monitor.scan","queue_depth":0,"unacked":0,"consumers":1,
   "reply_queue":"q.reply.monitor.scan","reply_depth":0,"reply_consumers":1,
   "dispatch_total":48,"rate_per_min":1.0,"avg_ms":374.6,
   "done_n":867,"late_n":1,"blocked_n":38,"dlq_total":0,
   "status":"idle","progress":null,"started_at":null,"task_id":null,"dispatch_task_id":null,"last_decision":null}]}
```

| 字段 | 注意 |
|---|---|
| `status` | `idle` / `working` / `blocked` / `stale`；`working` 时 `progress`/`task_id`/`dispatch_task_id`/`started_at` 才有值 |
| `avg_ms` | 该 mode 的历史均值，**没有样本时为 `null` 语义**（首批请求前后别拿它画曲线） |
| `blocked_n` | 累计 blocked 结果数，不是当前告警 |
| `queue_depth` / `reply_depth` | broker 现值（含未 ack 之外的新消息），与 `GET /api/bus/queues` 的 `messages` 同口径 |

### WebSocket /ws/bigscreen（不是 REST）

- 同源 WebSocket：`ws://<host>/ws/bigscreen`，无鉴权（要出内网再加 `?token=`，见 `web-ui/docs/bigscreen-api.md`）。
- 连上立刻推一帧 `snapshot`，之后按 `delta` 增量推；心跳与断线重连由前端负责，断了就回 `GET /api/bigscreen/snapshot` 兜底。
- 因为它不是 REST 路由，§2 索引表与本仓的接口审计都**不覆盖**它，改帧格式必须手写在 `docs/api/CHANGELOG.md`。

### `POST /api/dev/agents/{stage}/send`

`since v1.2.0` · 前端在用：[client.ts:167](../../web-ui/src/api/client.ts#L167) → DebugPage（「点我试试」）

契约细节在 `web-ui/docs/debug-send-api.md`，这里是服务端实测口径：

- body：`{"mode","input"?,"task_id"?,"scenario"?,"skip_validation"=false,"timeout_s"?}`；
  `mode` 用**短名**（`scan`），写全名 `monitor.scan` 会被契约拒收（硬类）；`timeout_s` 夹到 `1..120`。
  `input` 常规写法是**扁平业务字段**——`make_command` 自动包成两段式（`orchestrator` 区由服务端注入）；
  也允许直接给两段式：`orchestrator.task_id` 故意与信封不一致，就能演练 agent 侧硬拒收（进 DLQ，
  `reason=orchestrator_task_mismatch…`，见 CHANGELOG B10/B13）。
- **硬校验先行**（`v2.0.0` 批次语义，CHANGELOG B12）：**422 只剩硬类**——`mode` 不属于该 stage、
  或契约文档不可用，一条都不发（避免往 DLQ 灌垃圾）。业务字段（agent 区）按需填写，
  形状偏差**不再拦投**，在 200 回执的 `advisory_warnings` 里回显（agent 侧照样处理并计同名的数）：

```jsonc
{"detail":"硬校验未通过，未投递",
 "contract_errors":[{"path":"mode","message":"monitor 没有 classify 这个模式，可用：scan"}]}
```

- `skip_validation=true` 跳过 advisory 对照（**不豁免硬类**），此时 `advisory_warnings` 恒为空。
- 成功 **200**（实测 `monitor.scan`，走夹具：`payload` 没给非空 `jobs_filter`）：

```jsonc
{"task_id":"mock-01M8RYBG3X2G","idempotency_key":"mock-01M8RYBG3X2G:s1:1",
 "stage":"monitor","mode":"scan","published":1,"status":"ok","latency_ms":410,
 "evidence_rows":1,"evidence":[{"id":16257,"stage":"monitor","kind":"log_excerpt","excerpt":"Started by upstream project …"}],
 "dlq_rows":0,"dlq_reason":null,
 "advisory_warnings":[{"path":"input","message":"'scan_id' is a required property"}],  // 缺 hint 必填就是 200 + 这条提示
 "stage_runs":[{"stage":"monitor","mode":"scan","status":"done","detail":null}],
 "output":{"scan_id":"scan-doc-demo","observations":[{"obs_id":"obs-scan-doc-demo-1201","source":"mock-jenkins",
             "job":"os-staging-image","build":1201,"result":"SUCCESS","signal":"none","…":"…"}]}}
```

- `output` 读回来是**扁平业务区**：MQ 上的两段式（含 agent 回显）在编排层拆完才进台账与响应——
  回显比对不过的消息根本到不了这里（`result_echo_mismatch`，CHANGELOG B11）。

- `status` ∈ `ok` / `rejected` / `timeout`；落库的 task 状态相应为 `mock_done` / `mock_rejected` / `mock_timeout`（[app.py:1220-1222](../../orchestrator/src/iqe_orchestrator/app.py#L1220)，这三个是**演示专用的状态值**，不在 §5.1 的 16 态词表里），
  `task_id` 统一 `mock-` 前缀（不给 `task_id` 时自动生成 `mock-<ulid 前 12 位>`，`source="mock"`），台账里按前缀就能过滤、批量清。
- 与 `POST /api/ops/inject` 的分工：**别混用**。inject 是"故意发坏消息演练幂等与 DLQ"，payload 后端写死；
  本接口是"发一条**你给的**合法数据，看 agent 接不接、接了产出什么"。两者互不影响。
- 只由页面点击触发，不进 PlanResolver / 调度器 —— 它不是编排的一部分。

---

## 12. 下发批次与 taskid 反查（v2.0.0）

> **为什么需要这一节**：取消两级 taskid 之后，「一次下发给 monitor 的触发」不再是一张表、也没有 `/api/subtasks*`（已废弃）那样的二级端点族（那族已下线）。
> 它只存在于两个地方：派生出来的每条 task 的 `dispatch_task_id` 列，以及 `scans.dispatch_task_ids`（007 补的 jsonb 列）。
> 下面三个端点就是把这两处露出来给你对账用的。taskid 三段式的构造规则见 [07 §0.1](../architecture/07-通信契约总表.md)。

### `GET /api/dispatches`

`since v2.0.0` · 前端在用：[client.ts:145-146](../../web-ui/src/api/client.ts#L145)

参数：`limit`（默认 50）。返回 `{"items":[…], "count": <items 长度>}`，一行 = **一次下发**（按 taskid 的第二段随机值聚合）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `trigger_rand` | string | 16 位十六进制小写 = taskid 第三段（**legacy 行会聚成一行空字符串 `""`**：老 id 里没有下划线，`split_part(task_id,'_',3)` 返回空串） |
| `dispatch_count` | int | 这一组里出现过的不同 `dispatch_task_id` 数（正常是 1；不是 1 就说明有 id 撞了或数据被手工改过） |
| `dispatch_task_id` | string\|null | `min(dispatch_task_id)`：这次下发的触发 id `task_<32位时间戳>_<rand16>`；legacy 那行是 `null` |
| `task_count` | int | 这次下发派生出的 task 条数（1 条 pipeline → 1 条 task 后缀 `_0`；多条 → 每条各自带新的 16 位随机段） |
| `closed_count` | int | 其中已进入 `closed` / `closed_rejected` 的条数（`blocked` 不算关掉） |
| `first_at` / `last_at` | string(`+00:00`) | `min(created_at)` / `max(updated_at)` |

来源：[db.py:264-279 `list_dispatches`](../../orchestrator/src/iqe_orchestrator/common/db.py#L264) · [app.py:527-534](../../orchestrator/src/iqe_orchestrator/app.py#L527)。
判据：`task_count` 与 `closed_count` 相等 = 这批全部收敛；`task_count > closed_count` 且时间很久远 → 去 `GET /api/tasks?dispatch_task_id=…` 看卡在哪个 `status`。

### `GET /api/trigger/{rand16}`

`since v2.0.0` · 前端在用：[client.ts:147-149](../../web-ui/src/api/client.ts#L147)

「日志 / DLQ / 大屏上只截到最后 16 位」时的反查入口。走表达式索引 `idx_tasks_trigger on tasks ((split_part(task_id, '_', 3)))`。

| 结果 | HTTP | Body |
|---|---|---|
| 命中 | 200 | `{"trigger_rand":"ab12cd34ef56ab78","dispatch_task_id":"task_…_ab12cd34ef56ab78","task_count":3,"items":[…]}` |
| 路径参数不是 16 位小写十六进制 | **422** | `{"detail":"rand16 需要 16 位十六进制小写"}`（校验在 [app.py:541](../../orchestrator/src/iqe_orchestrator/app.py#L541)，不是 FastAPI 的 `loc/msg` 数组） |
| 没找到 | 404 | `{"detail":"trigger_rand_not_found"}` |

`items[]` 每条 7 键：`task_id` `dispatch_task_id` `job` `build` `signal` `status` `scan_id`
（[db.py:281-292 `find_by_trigger_rand`](../../orchestrator/src/iqe_orchestrator/common/db.py#L281)）；响应里的 `dispatch_task_id` 取的是**第一条**行算出来的（`dispatch_id_of(rows[0]["task_id"])`），
所以 legacy 行排在最前时它是 `null`。

### `GET /api/scans/{scan_id}`

`since v2.0.0` · 前端在用：[client.ts:150-151](../../web-ui/src/api/client.ts#L150)

一轮巡检的完整下钻（[app.py:556-583](../../orchestrator/src/iqe_orchestrator/app.py#L556)）：

```jsonc
{"scan":{… scans 全列，含 dispatch_task_ids …},
 "dispatch_task_ids":["task_…_rand16", …],   // scans.dispatch_task_ids 有值就用它，否则从 tasks 表 distinct 出来
 "trigger_rands":["rand16", …],               // 与上一一对应，现算
 "tasks":[… 最多 200 条，字段同 GET /api/tasks 但不带 stage_count/last_at …],
 "count": <tasks 长度>}
```

404：`{"detail":"scan_not_found"}`。
`dispatch_task_ids` 的对账口径：**以 `tasks` 表为准**，`scans.dispatch_task_ids` 是 007 之后补写的列；
007 之前建立的旧库这一列可能是 `[]`，端点会退回从 `tasks.dispatch_task_id` 聚合（代码注释里写明了这个取舍）。

---

## 评审暂停（review-pauses，v1.4.0）

> 这组端点由编排层`<REVIEW_PAUSES_ENABLED>`开关门控；开关关时设断点仍能落库但引擎不命中。
> 设计与状态码矩阵见 [C2 设计稿 §6/§7](../../docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md)（本地留档）。

### `POST /api/review-breakpoints`

`since v1.4.0` · 前端在用：[client.ts:285](../../web-ui/src/api/client.ts#L285)

给运行中任务的某一步设**一次性**断点（命中即拆）。Body：`{"task_id":"…","step_id":"…"}`。

| 结果 | HTTP | Body |
|---|---|---|
| 成功 | 201 | `{ok:true, task_id, step_id}` |
| task 不存在 | 404 | `{detail:"task_not_found"}` |
| task 终态/不再自动推进 | 409 | `{detail:{code:"task_not_advancing", status:"<终态名>"}}` |
| step 不在 `progress.plan_steps` | 422 | `{detail:"step_not_in_plan"}` |
| step 已在 `progress.completed` | 409 | `{detail:"step_already_completed"}` |

### `GET /api/review-breakpoints`

`since v1.4.0` · 前端在用：[client.ts:283](../../web-ui/src/api/client.ts#L283)

Query：`task_id?`。200 → `{items:[{task_id, step_id, created_at?}…]}`。

### `DELETE /api/review-breakpoints/{task_id}/{step_id}`

`since v1.4.0` · 前端在用：[client.ts:291](../../web-ui/src/api/client.ts#L291)

拆断点：200 `{ok:true}`；不存在 404 `{detail:"breakpoint_not_found"}`。

### `GET /api/review-pauses`

`since v1.4.0` · 前端在用：[client.ts:295](../../web-ui/src/api/client.ts#L295)

Query：`status?`（waiting/resuming/done）、`limit`（默认 50）。200 → `{items:[…]}`，每行含
`pause_id/task_id/gen/step_id/attempt/mode/agent_output/status/decision/created_at/decided_at`。
`agent_output` 是暂停瞬间的原判定存档，永不改写。

### `POST /api/review-pauses/{pause_id}/resume`

`since v1.4.0` · 前端在用：[client.ts:306](../../web-ui/src/api/client.ts#L306)

人工决定。Body：`{"action":"confirm|override|reject", "output"?:{…}, "actor":"…", "reason"?:string}`。

| 结果 | HTTP | Body |
|---|---|---|
| 已接受（非已跑完） | 202 | `{status:"resuming", pause_id}` |
| 未知 pause | 404 | `{detail:"pause_not_found"}` |
| action 非法 / actor 空 | 422 | `{detail:"invalid_resume_request"}` |
| reject 带 output / override 缺 output | 422 | `{detail:"reject_no_output"}` / `{detail:"override_requires_output"}` |
| override 契约校验失败 | 422 | `{detail:"output_schema_violation: …"}` |
| pause 非 waiting / claim 竞态失败 | 409 | `{detail:{code:"pause_not_waiting", status:"<当前态>"}}` |
| task 非 `waiting_review` | 409 | `{detail:"task_not_waiting_review"}` |
| decision 不可变（异 decision 重试） | 409 | `{detail:"decision_immutable"}` |
| worker busy | 409 | `{detail:"busy"}` |

> detail 一律为稳定错误码（含动态值的用 `{code, status}` 结构对象）；中英文案由前端按
> code 走 i18n（`web-ui/src/i18n/dicts/checkpoints.ts` 的 `checkpoints.err.*`），API 不背文案。

语义：`confirm` 按原输出续跑；`override` 用 `output` 覆盖并重算路由（须通过该 mode 的 output schema）；
`reject` 废弃任务——不写业务产物、不推进路由，任务转终态 `blocked`（`blocked_reason` 记 `human rejected` + reason），
reject 后不可再 resume（409）。`pause_id` 含 `#`，URL 路径须 percent-encode（`%23`）。
同 decision 重试幂等（202 重投递），不同 decision 409（不可变）。

### 配套可观测指标（`/metrics`）

`review_pauses_waiting`（当前等待数）、`review_pauses_oldest_waiting_seconds`（最老等待秒数）、
`review_pauses_decisions_total{action}`（确认/改判/废弃计数）、`tasks_recovery_failed_total`（启动恢复失败数）。

---

## checkpoint 标准 API（观测面，v1.4.0）

> 规格见 [doc 16 §3.2](../architecture/16-Checkpoint-Pause-Review标准API与测试策略.md)：
> **以 LangGraph 原语为准，不自造 second source of truth**——快照链一律从 checkpointer
> （`get_state_history` / `get_state`）读，业务表只做索引与审计。
> 契约冻结：`thread_id = task_id#gen`、`pause_id = task_id#gen:step_id:attempt`；
> `checkpoint_id` 由 checkpointer 生成，业务侧只存引用。
> `StateSnapshot` 字段语义（官方 checkpointers 文档）：`values`=状态通道值、`next`=待执行节点、
> `metadata`={source,writes,step}、`tasks[].interrupts`=待裁决 interrupt、`created_at`、`parent_config`。

### `GET /api/tasks/{task_id}/checkpoints`

`since v1.4.0` · 前端未调用（trace 页「状态快照链」数据源，A1）

Query：`gen?`（选代，缺省取 `progress.gen`）、`limit`（默认 100，上限 500）。
200 → `{"task_id, gen, thread_id, count, items":[…]}`，**最新在前**（官方倒序语义）；
404 `task_not_found`。每项（与 A2 单项同形状）：

```jsonc
{"checkpoint_id":"1ef6…","thread_id":"<task_id>#1","parent_checkpoint_id":"1ef5…"|null,
 "next":["step"],                       // 待执行节点（终态快照为 []）
 "metadata":{"source":"loop","step":3,"writes":{…}},
 "created_at":"2026-12-10T…+00:00",
 "values":{…该时刻完整状态通道…},         // serde 值以 default=str 兜底，个别值可能是字符串化的对象
 "tasks":[{"id":"…","name":"step","error":null,"interrupts":[{"id":"…","value":{…}}]}]}
```

### `GET /api/tasks/{task_id}/checkpoints/{checkpoint_id}`

`since v1.4.0` · 前端未调用（时间旅行查看任意快照，A2）

200 → 与 A1 单项同形状；`?gen=` 选代（checkpoint_id 只在对应 gen 的 thread 里有效）。
404 `task_not_found` / `checkpoint_not_found`。
⚠️ 陷阱：checkpointer 查无此 checkpoint 时 `get_state` **回显请求 config**（config 里 checkpoint_id 恒非空），
以响应里的 `created_at` 判断真实性。

### `GET /api/review-pauses/{pause_id}`

`since v1.4.0` · 前端未调用（待裁决卡片完整上下文，A3）

`pause_id` 含 `#` 与 `:`，URL 路径须 percent-encode（`%23`），与 resume 端点同坑。
200 →：

```jsonc
{"pause_id":"<tid>#1:g1:1","thread_id":"<tid>#1",
 "pause":{…review_pauses 行，同 59 端点…},
 "task":{…tasks 行（可 null：task 行被清时的防御形状）…},
 "interrupt":{          // 最新快照里 pause_id 匹配的待裁决 interrupt；已裁决/无快照时 null
   "checkpoint_id":"1ef6…","langgraph_task_id":"…","task_name":"step","interrupt_id":"…",
   "payload":{"pause_id":"…","task_id":"…","step_id":"g1","agent_output":{…},"verb":"…"}},
 "node_decl":{…nodes.json 节点声明（stage/mode/dispatch/…）…},
 "breakpoint_source":{"declarative":false,"api_breakpoint":null,"reentry":true}}
 // declarative=节点声明 dispatch.review_pause；api_breakpoint=当前断点行（命中即拆，waiting 行多半已 null）；
 // reentry=pause 仍 waiting/resuming（重入守卫依赖的事实）
```

404 `pause_not_found`。启动未就绪 503。

### `GET /api/tasks/{task_id}/pauses`

`since v1.4.0` · 前端未调用（业务表 × checkpoint 交叉视图，A5）

200 → `{"task_id, count, items":[…]}`：该 task 全部暂停行（含历史 gen，旧→新），每行 = 59 端点行
+ 交叉字段 `checkpoint_id`（来自快照历史的 interrupt 载荷，已裁决 pause 仍能交叉出当初的快照）
与 `checkpoint_thread_id`；无匹配快照时为 null（如 checkpointer 已清理）。404 `task_not_found`。

### `GET /api/review-pauses/stats`

`since v1.4.0` · 检查点页副标题行内联 KPI 数据源（doc 16 §5.3 效能三口径）

200 →：

```jsonc
{"hit_rate": 0.5,                      // 命中率 = 命中拆除的岗（removed_reason=hit）÷ 全部设岗行，≤100%
                                        //   （migrations/009 软删审计；仅 API 一次性断点，声明式岗哨不计入；
                                        //    分母 0（全新库）为 null）
 "hit_rate_factors": {"placed": 2, "hits": 1},   // 分子分母原样下发（hover 口径用）；db 缺席 null
 "latency_seconds": {                   // 已裁决暂停的响应时延（秒）；排除 replay 作废行 abandoned_by_replay
   "p50": 120.0, "p90": 240.0,          // 1 位小数；无样本时 null
   "samples": 2},                       // 参与分位的样本数
 "recovery": {                          // resume_incomplete 启动恢复扫描累计——进程内计数器，重启归零
   "scanned": 0, "resumed": 0,
   "success_rate": null}}               // resumed/scanned，4 位小数；分母 0 时 null
```

无 404 分支；db 缺席（未就绪）时 latency 全 null、samples 0、hit_rate null，recovery 仍回进程内计数实际值。

### `GET /api/review-pauses/counts`

`since v1.4.0` · 任务下拉「暂停×N」徽标数据源（按 task 全量聚合，不分页）

200 → `{"items":[…]}`，按 `latest_created_at` 倒序，每行：

```jsonc
{"task_id": "task_…",                   // 有台账的 task（跨 gen 合并进同一行）
 "waiting": 2,                          // waiting 行数；resuming 等过渡态不计入
 "done": 3,                             // done 行数（含 reject / abandoned_by_replay）
 "latest_created_at": "2026-12-10T07:38:07Z"}   // 该 task 最近一次暂停时间
```

无 404 分支；空台账回 `{"items": []}`。⚠️ 注册序在 `/api/review-pauses/{pause_id}` 之前，
否则 "counts" 被当 pause_id 吞掉。

---

## 相关文档

- [07-通信契约总表](../architecture/07-通信契约总表.md) — RabbitMQ 侧的 agent 契约、指标清单
- [08-后端请求与编排逻辑](../architecture/08-后端请求与编排逻辑.md) — 本文每个接口背后的完整调用链
- [09-编排层节点元数据化与热更新方案](../architecture/09-编排层节点元数据化与热更新方案.md) — 即将新增的 `/api/admin/*` 编辑接口
