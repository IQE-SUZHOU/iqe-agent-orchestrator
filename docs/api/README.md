# 北向 HTTP 接口文档 — Orchestrator API

> **API_VERSION：`v1.0.0`（2026-11-27）** · 代码基线 `f0004df` · 线上基线 `e429b0f7`
> 前端对接的唯一入口文档。**改接口必须同步改这里**，规则见 [§8 变更流程](#8-变更流程)。
> 变更历史单独看 [CHANGELOG.md](CHANGELOG.md)。
>
> **本版本前端待办**：4 条 ⚠️ BREAKING（B1–B4，`f0004df` Web 重构遗留，都是「服务端页面改 SPA」)，
> 其余 20 个端点与重构前一致。之后每次改动都会在本行更新。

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
| `/ui/*` | 真实静态文件直出；命中不到文件回落到 `index.html`（SPA history 深链 `/ui/cases/xxx` 可用） | [web.py:46-66](../../orchestrator/src/iqe_orchestrator/web.py#L46) |
| `/ui/api/xxx` | 返回 **404 纯文本** `not found`（防止把 API 请求当 SPA 壳返回 HTML） | 同上 `:53` |

`web-ui/dist` 不存在时，`/` 变成 **503 纯文本**提示未构建（[web.py:78](../../orchestrator/src/iqe_orchestrator/web.py#L78)）。

### 1.3 错误响应：三种形态，务必分别处理

| 情况 | 状态码 | Body | 例 |
|---|---|---|---|
| 业务错误 | 404 等 | `{"detail": "<英文码>"}` | `{"detail":"case_not_found"}`、`plan_not_found`、`plan_file_missing` |
| 业务错误（**中文**） | 404 | `{"detail": "没有 1999-01-01 的日报"}` | [app.py:238](../../orchestrator/src/iqe_orchestrator/app.py#L238) 是唯一中文 detail |
| 参数校验失败 | 422 | `{"detail":[{type,loc,msg,input,url}]}`（pydantic v2 数组） | 见下 |
| 未登记路径 | 404 | `{"detail":"Not Found"}` | FastAPI 默认 |
| 后端异常 | **500** | **纯文本** `Internal Server Error`（**不是 JSON**） | `GET /api/cases?limit=-1` 实测 |

`detail` 的类型**不稳定**（string 或 array），现有前端已正确防御（[client.ts:27](../../web-ui/src/api/client.ts#L27) `typeof body?.detail === "string"`）——改这块前先看这行。

```jsonc
// GET /api/cases?limit=abc → 422（实抓）
{"detail":[{"type":"int_parsing","loc":["query","limit"],
  "msg":"Input should be a valid integer, unable to parse string as an integer","input":"abc"}]}
```

> ⚠️ 后端**不会**在 422 里告诉你"哪个字段是必填"以外的业务约束；`ScanRequest` 全部字段可选，`{"}"` 之外怎么写都合法。

### 1.4 时间格式：两种并存（最容易踩）

| 格式 | 来源 | 例 |
|---|---|---|
| `2026-11-27T08:07:01.047640+00:00` | PostgreSQL `timestamptz` 直出（DB 列） | `case.created_at`、`trace.started_at` |
| `2026-11-27T08:07:02.446Z` | 应用内 `now_iso()`（JSONB blob 里的字段） | `progress.finished_at`、`case_report.written_at` |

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

`POST /api/scan`、`POST /api/report/daily`、`POST /api/cases/{id}/replay` **都没有幂等键**：连点两次就是两次扫描、两个日报任务、两代 replay。前端按钮必须自己 disable 到响应回来。

---

## 2. 端点索引（30 个）

图例：**UI** = 前端在用（`web-ui/src/api/client.ts`）；— = 前端未调用（测试/手工/排障用）。
定位正文条目：直接页内搜索路径，条目标题格式固定为 ``GET /路径`` 反引号包裹（一端点一节）。

| # | 方法 | 路径 | 用途 | UI | 标记 |
|---|---|---|---|---|---|
| 1 | GET | `/healthz` | 进程活着 | ✅ :48 | `v1.0.0` |
| 2 | GET | `/readyz` | 依赖就绪（探针用） | ✅ :49 | `v1.0.0` |
| 3 | GET | `/metrics` | Prometheus 文本 | — | `v1.0.0` |
| 4 | GET | `/api/counters` | 同上，给页面用 | ✅ :50 | `v1.0.0` |
| 5 | GET | `/api/config` | 4 个开关快照 | ✅ :123 | `v1.0.0` |
| 6 | POST | `/api/scan` | 触发一轮扫描并建 case | ✅ :62 | `v1.0.0` |
| 7 | GET | `/api/scans` | 扫描历史 | ✅ :56 | `v1.0.0` |
| 8 | GET | `/api/scenarios` | 可用 mock 场景清单 | ✅ :52 | `v1.0.0` |
| 9 | POST | `/api/report/daily` | 触发日报生成 | ✅ :64 | `v1.0.0` |
| 10 | GET | `/api/daily-report` | 读某天日报 | ✅ :126 | `v1.0.0` |
| 11 | GET | `/api/cases` | Case 列表（过滤） | ✅ :71 | `v1.0.0` |
| 12 | GET | `/api/cases/{id}` | Case 详情（4 段） | — | `v1.0.0` |
| 13 | GET | `/api/cases/{id}/detail` | 详情页一次取齐（11 段） | ✅ :72 | `v1.0.0` |
| 14 | GET | `/api/cases/{id}/trace` | 只要执行轨迹 | — | `v1.0.0` |
| 15 | GET | `/api/cases/{id}/plan` | 只要封存计划 | — | `v1.0.0` |
| 16 | GET | `/api/cases/{id}/plan.yaml` | 计划原文 YAML | ✅ :77 | `v1.0.0` |
| 17 | GET | `/api/cases/{id}/evidence` | 只要证据 | — | `v1.0.0` |
| 18 | POST | `/api/cases/{id}/replay` | 重跑一代（gen+1） | ✅ :74 | `v1.0.0` |
| 19 | GET | `/api/plans` | 计划列表 | ✅ :79 | `v1.0.0` |
| 20 | GET | `/api/workflows` | 工作流注册表 + mode 规则 | ✅ :86 | `v1.0.0` |
| 21 | GET | `/api/stats` | 8 组分组统计 | ✅ :54 | `v1.0.0` |
| 22 | GET | `/api/totals` | 首页 5 个 KPI | ✅ :53 | `v1.0.0` |
| 23 | GET | `/api/dlq` | 死信队列 | ✅ :120 | `v1.0.0` |
| 24 | POST | `/api/ops/inject` | 故障注入（幂等/DLQ 演示） | ✅ :130 | `v1.0.0` |
| 25 | GET | `/api/agents/contracts` | 12 个 agent 默认字段 + demos 样例 | ✅ :89 | `v1.1.0` |
| 26 | PUT | `/api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向的契约 | ✅ :97 | `v1.1.0` |
| 27 | POST | `/api/agents/contracts/validate` | 契约字段校验（不落库） | ✅ :105 | `v1.1.0` |
| 28 | GET | `/api/workflows/modes` | 画布 palette + 内置默认流程 | ✅ :111 | `v1.1.0` |
| 29 | GET | `/api/workflows/drafts/{key}` | 读编排草稿（`default` 只读） | ✅ :113 | `v1.1.0` |
| 30 | PUT | `/api/workflows/drafts/{key}` | 保存编排草稿 | ✅ :113 | `v1.1.0` |

外加非 API 路由：`/` 302、`/ui/*` SPA、`/docs`、`/openapi.json`。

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
          "nodes_history":[{"version":"2026-11-27.4","sha":"47f46cdd7a15","origin":"pg:2026-11-27.4"}]}}
```

只暴露 4 个开关 + 节点配置世代（[app.py:503-512](../../orchestrator/src/iqe_orchestrator/app.py#L503)），不是全量配置。密码类字段永不出现。

**`nodes` 段是未发布内容（doc 09 P4，随 v1.1.0 定版）**：`nodes_sha` 只给前 12 位；
`nodes_history` 是**本进程**换过的世代（新 → 旧，最多 10 条），不是库里的完整历史。
改配置要等 P5 的 `/api/admin/nodes/*`，现在读它是只读的。

> 🗑️ 建议前端把这条裸 fetch 收进 `client.ts`，否则接口变更审计扫不到它（审计工具确实扫到了：见 §8）。

---

## 4. 扫描与日报

### `POST /api/scan`

`since v1.0.0` · 前端在用：[client.ts:62-67](../../web-ui/src/api/client.ts#L62) → OverviewPage

**有副作用**：派 `monitor:scan` → 为每个观察建 case 并立即驱动图。`wait=true` 时会 `drain()` 等所有 case 跑完才返回（**可能几十秒**，注意前端超时与 nginx 超时）。

请求体（全部可选，[app.py:50-54](../../orchestrator/src/iqe_orchestrator/app.py#L50)）：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `scenario` | string\|null | `null` | mock 场景名，见 `/api/scenarios`；`null` = `default` |
| `lookback` | string | `"24h"` | 透传给 Monitor，后端不解析 |
| `jobs_filter` | string[]\|null | `null` | 透传 |
| `wait` | bool | `true` | ⚠️ 默认同步等 case 跑完；UI 想立刻返回要显式传 `false` |

成功（`status="done"`）：

```jsonc
{"scan_id":"01M8E0P7V7RP2JW130EGH71KCK","run_id":"01M8E0P7V7RP2JW130EGH71KCM",
 "status":"done",
 "counts":{"observed":3,"promoted":1,"suppressed":0,"cases_created":1,
           "errors_promoted":1,"observed_only":0},
 "cases":["01M8E0P85QM5KH5Y5VQ662V95F"],
 "observations":[/* Monitor 原始观察，14 字段，见 trace[0].output.observations */]}
```

Monitor 失败（**HTTP 200，不是 4xx**）：

```json
{"scan_id":"…","status":"blocked",
 "counts":{"observed":0,"promoted":0,"suppressed":0,"cases_created":0},
 "cases":[],"error":{"code":"…","message":"…"}}
```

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
| 200 | `{day, report_md, metrics}`（`daily_reports` 表；`metrics.cases` 是数组，实测 200 项） |
| 404 | `{"detail":"没有 1999-01-01 的日报"}` ← **中文 detail，全仓唯一** |

---

## 5. Case

### `GET /api/cases`

`since v1.0.0` · 前端在用：[client.ts:71-76](../../web-ui/src/api/client.ts#L71) → OverviewPage

查询参数（都可省略，**无校验**）：`status`、`signal`（`none`\|`error`）、`plan_source`（`workflow`\|`llm`\|`builtin`）、`limit`（默认 100，见 [§1.5](#15-分页与上限后端不校验)）。

返回 `{"items":[…], "count": <items 长度>}`。每项 = **`cases` 表 19 列 + 2 个计算列**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | ULID |
| `run_id` / `scan_id` | string / null | |
| `source` | string | 如 `mock-jenkins` |
| `job` / `build` | string / int\|null | |
| `signal` | `none`\|`error` | |
| `signature` | string\|null | |
| `status` | string | 状态机当前态，词表见 [§5.1](#51-case-status-词表16-个) |
| `workflow_key` | string\|null | `s1_observe_only`/`s2_full`/`s3_test_no_repro` |
| `plan_id` | string\|null | |
| `plan_source` | string\|null | `workflow`\|`llm`\|`builtin` |
| `priority` | int | `signal=="error"` → 1，否则 3 |
| `scenario_hint` | string\|null | mock 场景 |
| `progress` | object | **15 键运行态快照**，见 [§5.2](#52-progress-blob-进行中与完成后键集不同-) |
| `payload` | object | `{observation:{…14 字段}}` |
| `blocked_reason` | string\|null | 如 `graph_crash: …` |
| `created_at` / `updated_at` | string(`+00:00`) | |
| **`stage_count`** | int | 计算列：该 case 的 `stage_runs` 数 |
| **`last_at`** | string(`+00:00`)\|null | 计算列：最近一次 `started_at` |

> ⚠️ `stage_count` / `last_at` **只在列表接口有**，`GET /api/cases/{id}` 的 `case` 对象里**没有**（[db.py:173-194](../../orchestrator/src/iqe_orchestrator/common/db.py#L173) vs [:168](../../orchestrator/src/iqe_orchestrator/common/db.py#L168)）。详情页别复用列表的类型。
> ♻️ `progress` 在列表里保证非 null（[app.py:253-254](../../orchestrator/src/iqe_orchestrator/app.py#L253) 兜成 `{}`），但详情接口不兜。

#### 5.1 Case `status` 词表（16 个）

权威在 [plan.py:31-48](../../orchestrator/src/iqe_orchestrator/plan.py#L31)：`created` `triaged` `routed_internal` `routed_external` `remediated` `fix_verified` `fix_approved` `reproduced` `regression_checked` `bisected` `ticketed` `ticket_approved` `reported` `closed` `closed_rejected` `blocked`。终态只有 3 个会真正落地：`closed` / `closed_rejected` / `blocked`（[graph.py:725-756](../../orchestrator/src/iqe_orchestrator/graph.py#L725)）。

#### 5.2 `progress` blob：**进行中与完成后键集不同** ⚠️

| 键 | 进行中（`_persist` [graph.py:700-724](../../orchestrator/src/iqe_orchestrator/graph.py#L700)） | 完成后（`_run` [:241-265](../../orchestrator/src/iqe_orchestrator/graph.py#L241)） |
|---|---|---|
| `cursor` `step_status` `attempts` `completed` `loops` `review_loop_seq` `jump_count` `gen` `plan_id` `plan_source` `workflow_key` `degraded` | ✅ | ✅ |
| `plan_steps[].timeout_s` | ❌（元素只有 `id`/`stage`/`mode`） | ✅（多一个 `timeout_s`） |
| `requested_focus` | ✅ | ❌ **完成后就没了** |
| `updated_at` | ✅ | ❌ |
| `terminal_from` | ❌ | ✅ |
| `finished_at` | ❌ | ✅ |

前端要按"并集 + 可空"写类型，不能假设键恒定。`progress.plan_steps` 是**渲染步骤链的关键**（[StepChain.vue](../../web-ui/src/components/StepChain.vue) 在用）。

### `GET /api/cases/{id}`

`since v1.0.0` · 前端未用（详情页一次取齐走 `/api/cases/{id}/detail`；本端点留给排障脚本）

```jsonc
{"case":{/* cases 19 列，无 stage_count/last_at */},
 "plan":{…12 列} | null,
 "trace":[…],       // 见 §5.3
 "evidence":[…]}    // 见 §5.4
```

404 → `{"detail":"case_not_found"}`。`plan` 可为 `null`（case 还没定计划就崩了）。

#### 5.3 `trace[]` 元素（= `stage_runs` 全 15 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | |
| `case_id` | string\|null | **monitor 行为 `null`**（它不属于任何 case） |
| `run_id` / `scan_id` | string / null | |
| `stage` / `step_id` / `mode` | string | |
| `attempt` | int | 从 1 起 |
| `status` | string | `dispatched`\|`done`\|`blocked`\|`failed`\|`expired`\|`timeout`\|`late` |
| `idempotency_key` | string | **`{case_id或run_id}:{step_id}:{attempt}`**，全局唯一 |
| `started_at` / `finished_at` | string / null | |
| `latency_ms` | int\|null | |
| `output` | object\|null | 该 stage 的出参（结构随 stage/mode 变化，见 07 契约表） |
| `error` | object\|null | |

> ⚠️ `trace` **不是纯 `stage_runs` 查询**：它额外并入了 `case_id is null and run_id=… and stage='monitor'` 的行（[db.py:280-285](../../orchestrator/src/iqe_orchestrator/common/db.py#L280)），所以首条常是 monitor 且 `case_id=null`。前端按 `case_id` 过滤会把 monitor 步丢掉。

#### 5.4 `evidence[]` 元素

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | |
| `case_id` / `scan_id` | string / null | |
| `stage` / `kind` | string | kind 如 `distilled_log` |
| `uri` | string\|null | |
| `meta` | object | 如 `{note, fingerprint, original_bytes, distilled_bytes, distiller_version}` |
| **`excerpt`** | string\|null | **不是 `body`**——SQL 里 `left(body,400) as excerpt`（[db.py:128](../../orchestrator/src/iqe_orchestrator/common/db.py#L128)），最多 400 字符，全文取不到 |
| `created_at` | string(`+00:00`) | |

### `GET /api/cases/{id}/detail`

`since v1.0.0` · 前端在用：[client.ts:72](../../web-ui/src/api/client.ts#L72) → CaseDetailPage

详情页专用的聚合视图，11 段一次取齐（[app.py:419-466](../../orchestrator/src/iqe_orchestrator/app.py#L419)）：

```jsonc
{"case":{…}, "plan":{…}|null, "plan_yaml":"plan_id: …\n…",   // 字符串，可为 null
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

⚠️ 6 次 select **没有事务快照**，跑动中的 case 可能出现"trace 比 reviews 新"的轻微撕裂；轮询中的详情页要容忍。404 → `case_not_found`。

### `GET /api/cases/{id}/trace`

`since v1.0.0` · 前端**未调用**（`detail` 已覆盖）· 排障第一入口

返回 `{"items":[…stage_runs…]}`，元素 15 键，与 `GET /api/cases/{id}` 响应里的 `trace` 段同构。
**注意**：`monitor` 行的 `case_id` 是 `null`，靠 `run_id` 关联（`db.py:274-286`），所以列表里会混入同一次巡检的 monitor 记录——别按 `case_id` 二次过滤。

404：`case_not_found`

### `GET /api/cases/{id}/plan`

`since v1.0.0` · 前端**未调用**

返回 `plans` 表 12 列，**顶层平铺**（不包 `plan` 这层）：
`plan_id` `case_id` `source` `workflow_key` `degraded` `file_path` `yaml_sha256` `validator`(`plan-validator/v1`) `steps`(数组，元素 `{id,stage,mode,timeout_s,max_attempts}`) `rationale` `model`(`null` 或模型名) `created_at`。

404：`plan_not_found`

### `GET /api/cases/{id}/evidence`

`since v1.0.0` · 前端**未调用**

返回 `{"items":[…]}`，元素 9 键：`id` `case_id` `scan_id` `stage` `kind` `uri` `meta`(对象) `excerpt` `created_at`。

⚠️ 两个坑：正文只有 **`excerpt`**（`left(body,400)`，`db.py:128`），**没有 `body` 字段**；且它是 JSON **不是文件下载**（`Content-Type: application/json`，`uri` 常为 `null`）。
本端点**不做 404**：传不存在的 `case_id` 返回空数组。

### `GET /api/cases/{id}/plan.yaml`

`since v1.0.0` · 前端在用：[client.ts:77](../../web-ui/src/api/client.ts#L77)（拼 URL 直接下载）

`Content-Type: application/yaml`（**不是 JSON**）。

| 404 | 含义 |
|---|---|
| `plan_not_found` | DB 里没有计划记录 |
| `plan_file_missing` | DB 有记录但文件不在了 ← **`/var/lib/ci-triage` 是 emptyDir，Pod 重建后必然出现** |

> ⚠️ 前端处理 `plan_file_missing` 要有兜底文案（"封存文件已随 Pod 重建丢失"），否则用户看到的是天书。

### `POST /api/cases/{id}/replay`

`since v1.0.0` · 前端在用：[client.ts:74-77](../../web-ui/src/api/client.ts#L74)

重跑一代：`gen+1`、新 LangGraph 线程 `case_id#gen`、`attempts` 从历史最大值续排、状态打回 `created`。接口内 `sleep(0.2)` + `drain()`，**响应可能数秒**。

| 结果 | HTTP | Body |
|---|---|---|
| 成功 | 200 | `{"ok":true,"case_id":"…","gen":2}` |
| case 不存在 | **404** | `{"detail":"case_not_found"}` |
| 其它失败 | 404 | `{"detail":"replay_failed"}` |

> ⚠️ 成功响应 `ok:true` **不代表跑成功**，只代表已启动。真结果要回查 `GET /api/cases/{id}`（`progress.gen` 与 `status`）。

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
               "regression":["check","bisect"],"ticketing":["create"],"reporting":["case","daily"]},
 "path_matrix":{"s1_observe_only":["triage:classify","reporting:case"], … 共 5 条}}
```

| 字段 | 说明 |
|---|---|
| `items` | **来自 DB**（启动时从 YAML 灌入，[app.py:104-115](../../orchestrator/src/iqe_orchestrator/app.py#L104)），不是直接读文件 |
| `registry_dir` | 镜像内**只读**路径，前端别当可编辑路径展示 |
| `mode_rules` | 8 stage × 13 mode 的权威表 |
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
           "required_input":["case_id","evidence_count"]}],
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
| 422 | 空草稿、节点 id 重复、`mode` 不在 13 个 mode 里、分支 id 重复、非 fallback 分支的 `field` 不是该 mode 的真实输出字段、边引用不存在的节点/分支、一个分支两条出线、有环 |
| 403 | `key=default`（内置流程只读） |
| 503 | 校验过后没连库 |

成功：`{"ok":true,"key":"draft","sha256":"…","draft":{…}}`。

### `GET /api/stats`

`since v1.0.0` · 前端在用：[client.ts:54](../../web-ui/src/api/client.ts#L54) → HealthPage

8 组分组计数 + 计数器原文：

| 段 | 每项字段 |
|---|---|
| `cases` | `status` `signal` `plan_source` `n` |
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
{"cases":684,"stage_runs":3527,"plans":648,"evidence":6430,"dlq":9}
```

5 个全表 `count(*)`，无缓存。

### `GET /api/dlq`

`since v1.0.0` · 前端在用：[client.ts:120](../../web-ui/src/api/client.ts#L120) → HealthPage

`?limit=`（默认 20）。**只 select 7 列**（[app.py:329-333](../../orchestrator/src/iqe_orchestrator/app.py#L329)）：

| 字段 | 说明 |
|---|---|
| `id` `stage` `idempotency_key` `case_id` `reason` `created_at` | |
| `body` | **`left(body,600)`** 截断的信封 JSON 文本，前端要 `try { JSON.parse }` |

表里还有 `original_routing_key`、`redelivered` 两列**不返回**。
`reason` 常见值：`envelope_invalid`、`expired`、`contract_violation: …`、`consumer_rejected`、以及 x-death 原因。
**Agent 入参违约的真实原因只能在这里看到**（编排侧只会显示 `timeout`）。

### `POST /api/ops/inject`

`since v1.0.0` · 前端未调用（演示/测试用）

| 字段 | 类型 | 默认 |
|---|---|---|
| `kind` | string **必填** | — `bad_command` \| `duplicate_command` |
| `stage` / `mode` | string | `triage` / `classify` |
| `case_id` | string\|null | `null` → 自动生成 `inject-<ulid>` |
| `step_id` / `attempt` | string / int | `x1` / `1` |
| `publish_times` | int | 2（`duplicate_command` 时才生效） |

内部 `sleep(2.5)` 后回查 DB，返回：

```json
{"idempotency_key":"inject-01M8…:x1:1","case_id":"inject-01M8…",
 "published":2,"evidence_rows":1,"dlq_rows":1}
```

> ⚠️ 会**真实往总线发消息**，别在生产 case 列表旁随手点。缺 `kind` → 422。

---

## 7. 页面与静态资源

| 路径 | 行为 |
|---|---|
| `GET /` | **302** → `/ui/`（无 body）。书签/外部链接都靠它。镜像内 `web-ui/dist` 缺失时，这条被换成 **503** 纯文本「web-ui 未构建」（`web.py:77-82`）——两者互斥、代码里各注册一次 `GET /`，所以 `grep` 会看到两条 |
| `GET /ui/` | Vue SPA `index.html`（`<div id="app">` + `/ui/assets/index-*.js`） |
| `GET /ui/cases/{id}`、`/ui/plans`、`/ui/health` | 深链可用，回落到 `index.html` |
| `GET /docs` | Swagger UI（FastAPI 默认，`/openapi.json` 11 KB，24 个 path） |
| `GET /openapi.json` | 机器可读 schema，`components.schemas` = `ScanRequest` `DailyRequest` `InjectRequest` `HTTPValidationError` `ValidationError` |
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
* 路径比较会把 `{case_id}` 与前端 `${encodeURIComponent(id)}` 归一为 `{}`；`${q(...)}` 视为 query 丢弃。写法偏离这两类的调用点可能扫不到。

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
| 3 | 列表接口的 `stage_count`/`last_at` 在详情接口里没有 | [db.py:189](../../orchestrator/src/iqe_orchestrator/common/db.py#L189) | 两个 `CaseRow` 类型分开 |
| 4 | `limit=-1` → **500 纯文本** | 线上实抓 | 前端夹住 `1..200` |
| 5 | 时间格式 `+00:00` 与 `Z` 混用 | §1.4 | 统一转 `Date` 再比较 |
| 6 | `evidence` 只有 `excerpt`（≤400 字符），无 `body` | [db.py:128](../../orchestrator/src/iqe_orchestrator/common/db.py#L128) | 文案写"节选" |
| 7 | `plan_file_missing` 是预期内的（emptyDir 重建） | [20-orchestrator.yaml](../../deploy/k8s/20-orchestrator.yaml) | 兜底文案 |
| 8 | `detail` 有 string / array 两种，且有一个中文 | §1.3 | 保留 `typeof` 判断 |

---

## 相关文档

- [07-通信契约总表](../architecture/07-通信契约总表.md) — RabbitMQ 侧的 agent 契约、指标清单
- [08-后端请求与编排逻辑](../architecture/08-后端请求与编排逻辑.md) — 本文每个接口背后的完整调用链
- [09-编排层节点元数据化与热更新方案](../architecture/09-编排层节点元数据化与热更新方案.md) — 即将新增的 `/api/admin/*` 编辑接口
