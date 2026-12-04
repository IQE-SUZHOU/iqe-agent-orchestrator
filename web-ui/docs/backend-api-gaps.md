# 前端所需、后端未实现的接口清单

> **更新（2026-12-01）：巡检改成"计划驱动"，本分支新增 9 个端点并已实现**——
> `GET/POST /api/inspections`、`PUT/DELETE /api/inspections/{plan_id}`、`POST /api/inspections/{plan_id}/run`、
> `GET /api/inspections/{plan_id}/execs`、`GET /api/inspection-executions`、`GET /api/jenkins/status`、
> `GET /api/jenkins/pipelines`（契约与语义见 [inspection-api.md](inspection-api.md)）。
> `/ui/scans` 页面已换成巡检计划页；`POST /api/scan` / `GET /api/scans` 保留，但契约上它等于
> "没有 `inspection` 块"→ Monitor 走夹具并标 `source: mock-jenkins`，页面上单独放在
> 「一次性巡检（不建计划）」里并写明不是 Jenkins 真值。下面的盘点数字**不含这批新增端点**。

> **更新（2026-11-30）：Agent 契约与 Workflow 编排两块已联调，本文 §3 / §4 中的 P0/P1
> 变成"已实现"，保留原始盘点作为历史依据。**
> 已实现：`GET /api/agents/contracts`、`PUT /api/agents/contracts/{mode_key}/{direction}`、
> `POST /api/agents/contracts/validate`、`GET /api/workflows/modes`、
> `GET /api/workflows/drafts/{key}`、`PUT /api/workflows/drafts/{key}`。
> 仍未实现：会话域（`POST /api/chat` 等）、`GET /api/agents/contracts/export`、
> `POST /api/agents/contracts/publish`、`DELETE /api/workflows/drafts/{key}`、
> `POST /api/workflows/validate|publish`、`POST /api/workflows/{key}/run`、
> 模拟投递 `POST /api/dev/agents/{stage}/send`（**新增 §11**：前端 `/debug`「点我试试」页已按契约写好）、
> Event Bus 配置 `GET /api/bus/topology` 与 `PUT /api/bus/agents/{stage}`（**§12：已实现**，前端 `/bus` 页已接真接口）、
> 大屏实时通道 `WS /ws/bigscreen` 与队列等待量 `GET /api/bus/queues`（**§13**：两份大屏实现都按同一契约写，读不到就显示「未接入」或带「演示」标记）。
> **2026-12-01 复核**：这两项已在**另一条分支** `feature/jsd_bigscreen_3d_bg` 实现并被本机 `:8080` 进程跑起来（实测见 §13）；
> 但**不在本分支**，而且 `bigscreen3d/` 前端仍没有任何网络调用，所以大屏上还是模拟数。
> 联调后的形状以 [agent-contracts-api.md](agent-contracts-api.md)、[workflow-api.md](workflow-api.md)
> 与 `code/docs/api/README.md` 为准（本文 §3 / §4 的响应形状是设计稿，字段更少）。

盘点范围：`web-ui`（`/ui/*` SPA）与大屏（本分支的 `web-ui/bigscreen/` 已移除，现役大屏在分支 `feature/jsd_bigscreen_3d` 的 `bigscreen3d/`）对 orchestrator 的全部
HTTP / WebSocket 依赖。
本表是它写下那天的快照（当时在比对「本分支」与 `feature/jsd_bigscreen_3d_bg`）。**其中一部分已经过期**：
本分支后来实现了 `POST /api/chat` 与 `GET /api/chat/health`（编排层侧 `orchestrator/src/iqe_orchestrator/chat_api.py`，
登记在 `docs/api/README.md` §13），所以凡是把 `/api/chat` 记成「未实现」或「需 `VITE_CHAT_BACKEND=http`」的行都作废，
下面这些计数也没有随之重算。要当前口径请看 `docs/api/README.md` 的端点索引表；本表留着是因为它对**其它**未实现项
（会话服务端化、契约导出/发布、工作流发布）仍然有效。

判定依据：前端调用面 `src/api/client.ts`、`src/api/chat.ts`、大屏侧 `bigscreen3d/js/data.js`（历史参照 `bigscreen/src/live.ts`，提交 `1a40757`）；后端路由表
`web-worktree/orchestrator/src/iqe_orchestrator/app.py`。

## 0. 结论

| 项 | 数量 |
| --- | --- |
| 前端当前已发起的请求 | 25（client 22 + `POST /api/chat` 1 + 大屏侧 `WS /ws/bigscreen` 与 `GET /api/bus/queues` 2，大屏载体在 `feature/jsd_bigscreen_3d`） |
| 后端已实现（本分支） | 19（client 其余 19 个方法全部命中；大屏复用了其中 5 个） |
| 后端已实现（另一分支 `feature/jsd_bigscreen_3d_bg`，即当前 `:8080`） | 21（上述 19 + `GET /api/bus/queues`、`WS /ws/bigscreen`；另给了 `GET /api/bigscreen/snapshot`、`/api/bus/queues/{queue}/peek`） |
| **本分支未实现** | **24**（P0 5 / P1 10 / P2 9）；按另一分支算则 **22**（§13 两项 P1 已落地） |
| 其中已被前端调用、只差后端 | 本分支 6 / 另一分支 4（`POST /api/chat` 需 `VITE_CHAT_BACKEND=http`；`POST /api/dev/agents/{stage}/send` 见 §11；`GET /api/bus/topology` 与 `PUT /api/bus/agents/{stage}` 见 §12。§13 那两项在另一分支已实现，**但 3D 前端并没有去调它**） |
| 其余 18 个：页面已就绪、尚未接线 | 会话 3 + 契约 5 + 编排 8 + 系统 2 |

现状：19 个已实现端点覆盖了工作台、任务、计划、巡检、日报、运行状态、Case 详情全部只读页；
缺口集中在六块——**聊天通道、Agent 契约配置、Workflow 编排、模拟投递（§11）、Event Bus 配置（§12）、
大屏实时通道与队列水位（§13）**。

## 1. 总览

| # | 模块 | 接口 | 优先级 | 前端位置 | 当前兜底 |
| --- | --- | --- | --- | --- | --- |
| 1 | 聊天 | `POST /api/chat` | P0 | `src/api/chat.ts:98` | mock 适配器，状态行标「未接入」 |
| 2 | 契约 | `GET /api/agents/contracts` | P0 | `src/pages/AgentSettingsPage.vue:36` | `src/data/agent-contracts.ts` 本地样例 |
| 3 | 编排 | `GET /api/workflows/modes` | P0 | `src/pages/WorkflowPage.vue:603` | 同上，本地样例 |
| 4 | 编排 | `GET /api/workflows/drafts/{key}` | P0 | `WorkflowPage.vue:603` | `localStorage["iqe.workflow.draft"]` |
| 5 | 编排 | `PUT /api/workflows/drafts/{key}` | P0 | `WorkflowPage.vue:532` | 同上，防抖 500ms |
| 6 | 契约 | `PUT /api/agents/contracts/{mode_key}/{direction}` | P1 | `AgentSettingsPage.vue:116` | `localStorage["iqe.agent.contracts"]` |
| 7 | 契约 | `POST /api/agents/contracts/validate` | P1 | `AgentSettingsPage.vue:143` | `src/utils/jsonCheck.ts` 本地校验 |
| 8 | 编排 | `DELETE /api/workflows/drafts/{key}` | P1 | `WorkflowPage.vue:483`（清空） | 只清 localStorage |
| 9 | 编排 | `POST /api/workflows/validate` | P1 | `WorkflowPage.vue` issues 计算 | `src/utils/dag.ts` 本地校验 |
| 10 | 编排 | `POST /api/workflows/publish` | P1 | 无入口（待加按钮） | 仅「导出」下载 JSON |
| 11 | 编排 | `GET /api/workflows/{key}` | P2 | 无入口 | 只能读列表 |
| 12 | 编排 | `POST /api/workflows/{key}/run` | P2 | 无入口 | 无 |
| 13 | 编排 | `GET /api/runs/{run_id}` | P2 | 无入口 | 无 |
| 14 | 契约 | `GET /api/agents/contracts/export` | P2 | 本地导出已够 | 前端下载 |
| 15 | 契约 | `POST /api/agents/contracts/publish` | P2 | 无入口 | 保存即本地生效 |
| 16 | 聊天 | `GET /api/chat/sessions` | P2 | `src/stores/chat.ts:24` | localStorage，上限 50 |
| 17 | 聊天 | `GET /api/chat/sessions/{id}/events` | P2 | `ChatPage.vue:148` 占位 | 空占位 |
| 18 | 聊天 | `POST /api/chat/sessions/{id}/cancel` | P2 | 无入口 | AbortController |
| 19 | 系统 | `PUT /api/config` | P2 | `SettingsPage.vue` 只读 | 只读展示 |
| 20 | 调试 | `POST /api/dev/agents/{stage}/send` | P1 | `src/pages/DebugPage.vue`「点我试试」 | 请求预览 + curl；`/api/ops/inject` 能投但 input 写死、已知必被拒（§11） |
| 21 | Event Bus | `GET /api/bus/topology` | P1 | `src/pages/BusPage.vue:138` | `src/data/bus-topology.ts` 本机镜像（抄自 `common/bus.py` 等三处），页面标注来源 |
| 22 | Event Bus | `PUT /api/bus/agents/{stage}` | P1 | `src/pages/BusPage.vue:234` | 改动存 `localStorage["iqe.bus.config.v1"]` + 请求预览 + curl（§12） |
| 23 | 大屏 | `WS /ws/bigscreen` | P1 | ⚠️ 后端已在 `feature/jsd_bigscreen_3d_bg` 实现；**前端 `bigscreen3d/js/` 没有连接代码**（待补 `live.js`） | 接口侧：首帧 `snapshot` + `agent_metrics`/`node_status` 每 2s + 15s `ping` 实测通过；大屏侧仍靠 `sim.js` 自模拟 |
| 24 | 大屏 | `GET /api/bus/queues` | P1 | ⚠️ 同上：后端已实现（13 条队列、`messages_ready/unacked/consumers` 齐全）；**前端未调用** | 大屏「等待处理数据量」目前仍是 `sim.js` 造的数，不是 broker 真值 |

---

## 2. 聊天域（4 个）

契约正文已存在：`web-ui/docs/chat-contract.md`（请后端按该文件实现，不要另立格式）。

### 2.1 `POST /api/chat` — P0

- **用途**：助手页对话，SSE 流式返回 Markdown 增量。
- **调用点**：`src/api/chat.ts:98`，仅在 `VITE_CHAT_BACKEND=http` 时启用；`live=false` 时页面显示「后端未接入」。
- **请求**：`{ "session_id": "mq3x9k2a", "message": "最近哪些 Case 被 blocked？", "case_id": null }`
- **响应**：`text/event-stream`，`data: {"text":"..."}` 逐块，`data: [DONE]` 或 `data: {"done":true}` 结束；
  错误可走 4xx/5xx JSON 或流内 `data: {"error":"..."}`。
- **后端落点**：复用 `plan.py: LLMPlanner` 同一套模型端点（`PLAN_LLM_ENDPOINT`），
  `MOCK_LLM_ENABLED=true` 时返回固定文案便于联调；工具调用先只做只读（`/api/cases`、`/api/stats`、`/api/dlq` 的内部函数调用），不要在前端复制。
- **验收**：`curl -N` 能看到多帧；前端 `VITE_CHAT_BACKEND=http` 构建后状态行变为「后端 /api/chat」，正文逐块出现。

### 2.2 `GET /api/chat/sessions` — P2

- 返回 `{ items: [{ id, title, created_at, updated_at, case_id, status }] }`；`status ∈ running|unread|done`。
- 用于替换 `stores/chat.ts` 的 localStorage（当前上限 50 个会话，跨设备不可见）。

### 2.3 `GET /api/chat/sessions/{id}/events` — P2

- 返回会话轨迹时间线：`{ items: [{ ts, kind: "user|assistant|tool", name?, text?, case_id? }] }`。
- 「会话轨迹」Tab 目前是占位（`ChatPage.vue:148` 提示「需要后端 /api/chat」）。

### 2.4 `POST /api/chat/sessions/{id}/cancel` — P2

- 停止生成；前端当前用 `AbortController` 断开流，服务端要能感知 `disconnect` 并终止模型调用。

---

## 3. Agent 契约域（5 个）

### 3.0 接入前必须先对齐：3 个 mode 命名不一致（阻塞项）

前端模拟数据 `src/data/agent-contracts.ts` 的 12 个 key 与 `stage-contracts.json` 的 `x-mode-authority` 有 3 处不同，
另有 1 个缺失。**不修正则任何契约接口都会 404/422**：

| 前端 key | 后端权威 mode | 说明 |
| --- | --- | --- |
| `triage.route` | `triage.classify` | 改名 |
| `remediation.propose` | `remediation.fix` | 改名 |
| `ticketing.file` | `ticketing.create` | 改名 |
| （前端缺失） | `reporting.case` | 后端有 case 与 daily 两个模式 |

后端权威：`orchestrator/src/iqe_orchestrator/common/contracts.py: MODE_AUTHORITY`
（8 个 stage / 12 个 mode）。前端需同步改 `data/agent-contracts.ts` 与 `data/workflow.ts` 的 `BRANCH_HINT`。

### 3.1 `GET /api/agents/contracts` — P0

- **用途**：Agent 设置页的 12 个模式列表 + input/output 契约。
- **响应**：

```jsonc
{
  "items": [{
    "mode_key": "reviewer.gate1",
    "stage": "reviewer",
    "mode": "gate1",
    "input_schema": { /* stages.reviewer.input.properties.input + $defs */ },
    "output_schema": { /* 同理 */ },
    "required_input": ["case_id", "source", "job", "signal", "rca"],
    "required_output": ["case_id", "gate", "verdict", "decision"],
    "sample_input": { /* 可选，demos/<stage>/input.json 的 payload */ },
    "sample_output": { /* 可选 */ },
    "source": "default",
    "updated_at": null
  }],
  "generated_at": "2026-11-30T10:00:00Z"
}
```

- **后端落点**：`common/contracts.py` 已有 `contracts_doc()`、`validate_stage_contract(stage, which)`、
  `MODE_AUTHORITY`、`path_matrix()`，只需把 stage 级 envelope 拆成 12 个 mode 视图
  （`stages[stage].input.properties.input` 是 payload schema，`$defs` 要一并带出以支持 `$ref`）。
- **注意**：`title/label/summary/icon` 后端没有，建议前端保留本地文案表按 `mode_key` 匹配，接口只负责 schema 与必填字段。

### 3.2 `PUT /api/agents/contracts/{mode_key}/{direction}` — P1

- `direction ∈ input|output`；body `{ "content": { /* JSON 对象 */ } }`。
- 200 `{ ok: true, mode_key, direction, updated_at }`；422 `{ ok: false, errors: [{ path, message }] }`。
- **存储建议**：新表 `agent_contracts(mode_key, direction, content jsonb, updated_at, primary key(mode_key,direction))`，
  **不要改写 `stage-contracts.json`**（它是 schema 权威，被 runtime 校验直接使用）。
- **待确认**：前端编辑器改的是「样例 JSON」而非 schema；保存后是只影响 UI 预览，还是要作为该 mode 的样例进编排？见 §8。

### 3.3 `POST /api/agents/contracts/validate` — P1

- body `{ mode_key, direction, content }` → `{ ok, errors: [{path, message}], warnings: [] }`。
- 直接调 `validate_stage_contract(stage, direction)` 后跑 `jsonschema`（agents 侧 `runtime.py:188` 已有同款校验代码可抄）。
- 前端现在只做语法 + 顶层必填（`src/utils/jsonCheck.ts`），服务端结果会并入同一状态条。

### 3.4 `GET /api/agents/contracts/export` — P2

- 返回单个 JSON 文件（全部契约，与前端「打开配置文件」下载结构一致）。前端本地导出已可用，优先级低。

### 3.5 `POST /api/agents/contracts/publish` — P2

- 仅当「保存不立即生效」时需要；在 §8 第 2 条确认前不要实现。

---

## 4. Workflow 编排域（7 个）

数据形状与校验规则见 `web-ui/docs/workflow-api.md`（草稿 JSON 与「导出」产物完全一致）。

### 4.1 `GET /api/workflows/modes` — P0

- 左侧 palette 与分支字段下拉的数据源。
- 响应：`{ items: [{ mode_key, stage, mode, label?, output_fields: ["decision", "path", ...], required_input: [...] }] }`。
- 后端可用 `contracts_doc()` 生成，`output_fields` 取 `output_schema.properties` 的键。

### 4.2 `GET /api/workflows/drafts/{key}` — P0

- 200 返回草稿 JSON（`key/nodes/edges`）与 `{ updated_at, version }`；无草稿返回 200 + `{ "empty": true }` 或 404（二选一，需前端配合）。
- 前端默认 `key="draft"`。

### 4.3 `PUT /api/workflows/drafts/{key}` — P0

- body 为草稿 JSON；返回 `{ ok, updated_at, version }`（`version` 用于乐观锁，冲突回 409）。
- **存储建议**：新迁移 `002_workflow_drafts.sql`：
  `create table workflow_drafts(key text primary key, doc jsonb not null, version int not null default 1, updated_at timestamptz not null default now());`
- 现无任何草稿表（`001_init.sql` 只有 `workflows` 与 `plans`，前者是已发布注册表）。

### 4.4 `DELETE /api/workflows/drafts/{key}` — P1

- 对应画布「清空」按钮；204/`{ok:true}`。

### 4.5 `POST /api/workflows/validate` — P1

- body 草稿 JSON；返回 `{ ok, errors: [{code, node_id?, message}], warnings: [...] }`。
- 规则必须与前端一致（`docs/workflow-api.md §3`）：环、同分支多边、多起点、不可达、必填输入无上游；
  后端可用 `networkx` 或照抄 `utils/dag.ts` 语义。

### 4.6 `POST /api/workflows/publish` — P1

- **目的**：把画布 DAG 变成 `PlanResolver` 能加载的 registry 条目（`/plans` 页与编排引擎共用）。
- body：`{ key, title, priority, enabled, match: { signal, job_pattern, signature_family_prefix }, draft: {...} }`。
- 响应：`{ ok, key, version, registry_dir }`。
- **后端落点**（现成能力已具备）：
  1. 把 DAG 编译成 `Workflow.steps`（`plan.py` 的 `normalize_steps` 需要的线性/依赖结构）——**这是设计难点，见 §8 第 5 条**；
  2. 写 `cfg.workflows_dir/<key>.yaml`（`PlanResolver.load_registry()` 只读 `*.yaml`）；
  3. `RT.resolver.load_registry()` 重载；
  4. 复用 `app.py:102-115` 启动时的固化逻辑（`db.upsert_workflow(...)` + `prune_workflows`），建议抽成 `sync_registry_to_db()` 供启动与发布共用。
- **阻塞点**：草稿是 DAG + 分支条件，`Workflow.steps` 是步骤列表；同时 `workflows` 表已有 `match` 字段，
  但 DAG 的「分支即端口」与现有 `s1/s2/s3` 线性工作流语义不同。需要先定编译规则，否则此接口只能做「存草稿 + 校验」。

### 4.7 `POST /api/workflows/{key}/run` + `GET /api/runs/{run_id}` — P2

- 试跑草稿：`POST { key, case_id?, dry_run? }` → `202 { run_id }`；轮询 `GET /api/runs/{run_id}` → `{ status, steps: [...], log }`。
- 或改为 SSE `GET /api/runs/{run_id}/events`。前端暂无入口，需同时加「试跑」按钮。

### 4.8 `GET /api/workflows/{key}` — P2

- 读取单条已发布 workflow（含 steps/version），用于「编辑已发布」；当前 `/api/workflows` 只给列表，
  没有按 key 的详情端点（`app.py:316` 仅 `items/registry_dir/mode_rules/path_matrix`）。

---

## 5. 系统域（2 个，可选）

| 接口 | 优先级 | 用途 | 备注 |
| --- | --- | --- | --- |
| `PUT /api/config` | P2 | 设置页若要能改 `plan_mode` / `scan_interval_s` / `repro_enabled` / `ticket_autocreate` | 当前 `/api/config` 只读；改动要落 env 或 DB 并热生效，需产品确认 |
| `GET /api/agents/status` | P2 | 展示 8 个 agent 进程健康（各 agent 已有 `/healthz`、`/metrics`） | 现有设置页无此区块，属新增能力 |

---

## 6. 已实现接口对照（19 个，无需后端改动）

| 前端方法 | 路径 | 使用页面 |
| --- | --- | --- |
| `healthz` / `readyz` | `GET /healthz`、`GET /readyz` | 聊天页页头、运行状态 |
| `counters` | `GET /api/counters` | 运行状态 |
| `scenarios` / `totals` / `stats` | `GET /api/scenarios`、`/api/totals`、`/api/stats` | 工作台 |
| `scans` / `runScan` | `GET /api/scans`、`POST /api/scan` | 巡检 |
| `triggerDaily` / `dailyReport` | `POST /api/report/daily`、`GET /api/daily-report` | 日报 |
| `cases` / `caseDetail` / `replay` / `planUrl` | `GET /api/cases`、`/api/cases/{id}/detail`、`POST /api/cases/{id}/replay`、`/api/cases/{id}/plan.yaml` | 任务、Case 详情 |
| `plans` / `workflows` | `GET /api/plans`、`GET /api/workflows` | 计划 |
| `dlq` / `inject` | `GET /api/dlq`、`POST /api/ops/inject` | 运行状态 |
| `config` | `GET /api/config` | 设置、聊天页头 |

注：`GET /api/cases/{id}/detail`、`/api/totals`、`/api/counters`、`/api/config` 只存在于
`web-worktree` 分支，`backend/` 副本尚未同步这 4 个端点——部署以哪份为准需要先确认，否则前端 4 个页面会 404。

---

## 7. 建议排期

| 批次 | 内容 | 依赖 | 预估 |
| --- | --- | --- | --- |
| 第 1 批 | `GET /api/agents/contracts`、`GET /api/workflows/modes`、GET/PUT `drafts/{key}` | `contracts.py` 现成；drafts 需迁移 | 1~1.5 天 |
| 第 2 批 | `PUT contracts/{mode}/{dir}`、`POST contracts/validate`、`DELETE drafts`、`POST workflows/validate` | 第 1 批的存储 | 1 天 |
| 第 3 批 | `POST /api/chat`（SSE） | 模型通道（可先 mock LLM 联调） | 1~2 天 |
| 第 4 批 | `POST workflows/publish` | **需先定 DAG → steps 编译规则**（§8 第 5 条） | 设计 1 天 + 实现 2 天 |
| 第 5 批 | `run` / `runs/{id}`、会话 3 个、`PUT config`、`agents/status` | 产品确认 | 按需 |
| 第 6 批 | 大屏：`GET /api/bus/queues`（先做，复用 broker 客户端）+ `WS /ws/bigscreen` | 与 §12 共用 broker 客户端；WS 可先只推 `snapshot` + `agent_metrics`，`flow` 靠现有信封时间戳 | 队列水位 0.5 天 + WS 首版 1~1.5 天 |

## 8. 跨接口待确认（直接决定接口形状）

1. **契约自定义的语义**：保存的是「样例 JSON」还是「模式 schema」？建议只存样例，schema 仍以 `stage-contracts.json` 为权威。
2. **契约保存是否立即生效**，还是需要 publish 动作（决定是否要 3.5）。
3. **草稿是否按用户/租户隔离**：要隔离则 `workflow_drafts` 增加 `owner`，路径变 `/api/workflows/drafts/{owner}/{key}`。
4. **分支比较的值类型**：草稿里 `value` 统一是字符串，服务端是否按契约把 `"true"`/`"3"` 还原成 bool/number。
5. **DAG 与现有 Workflow 的关系**（最关键）：发布时是把 DAG 编译成一条 `steps` 工作流，还是新增「DAG 型 workflow」类型？
   现有 registry 的 `match` 只按 `signal/job/signature` 选一条线性计划；画布分支语义更接近 workflow 内部的路由。
   在这个问题定下来之前，§4.6、§4.7 无法定契约。
6. **一个分支是否允许多条边**：当前前端限制为 1 条（连新目标即替换），若要一对多需同时改前端与校验。
7. **字段映射是否显式化**：现在靠字段名隐式匹配上下游；若要改名字段或注入常量，`nodes[]` 需要 `input_map`。
8. **试跑语义**：一次试跑是「只算不执行（dry-run 计划预览）」还是「真跑一个 case」；决定 `run` 是否写库、是否要轮询。

---

## 9. 前端接线清单（后端就绪后逐项改）

| 位置 | 改动 |
| --- | --- |
| `src/api/client.ts` | 新增 12 个方法：agentContracts / saveAgentContract / validateAgentContract / workflowModes / loadWorkflowDraft / saveWorkflowDraft / deleteWorkflowDraft / validateWorkflow / publishWorkflow / runWorkflow / getRun / (可选) getWorkflow |
| `src/data/agent-contracts.ts` | 降级为接口失败兜底；先修 3 个 mode 命名（§3.0） |
| `src/data/workflow.ts` | `BRANCH_HINT` 的 mode 键同步修正 |
| `AgentSettingsPage.vue` | `readStore()`/`persist()` 换 GET/PUT，保存提示去掉「后端接口未接入」 |
| `WorkflowPage.vue` | `load()`/`save()`/`clearAll()` 换草稿接口；`issues` 与服务端 validate 合并；新增「发布」按钮 |
| `src/api/chat.ts` | 无需改动，`VITE_CHAT_BACKEND=http` 即切换 |
| `src/stores/chat.ts` | 会话持久化迁移到 `/api/chat/sessions`（可延后） |
| `tools/api_contract_check.py` | 为每个新端点补一条断言（现有文件已含 `GET /api/workflows` 的检查写法） |
| 大屏侧 `bigscreen3d/js/data.js`（分支 `feature/jsd_bigscreen_3d`） | 接口就绪后**前端不用改形状**：`GET /api/bus/queues` 一有 200，12 个收件室立刻从「演示」换成真队列水位；`/ws/bigscreen` 一通可通，徽章自动从「轮询 2s（WS 未接入）」变「WebSocket」，驿使投递开始带 `case_id` |
| 大屏侧的演示开关 | 接上 §13.2 后把「演示补位」默认值改为关（默认开只是为了没接口时也能演示布局，canvas 版与 Three.js 版都是这个约定） |

## 10. 验收口径

1. 每个新端点先加进 `orchestrator/tools/api_contract_check.py`，CI 跑通再交前端。
2. 前端联调以「关掉本地兜底仍可用」为准：清 `localStorage` 后刷新，Agent 契约与 Workflow 草稿仍能加载。
3. 契约接口以 `stage-contracts.json` 为准做 422 拒绝，禁止出现「前端保存成功、后端拒绝执行」的静默劣化。

---

## 11. 模拟投递（1 个，2026-11-30 新增）—— **已实现（2026-12-02）**

> 更新：`POST /api/dev/agents/{stage}/send` 已在 dev 集群可用并端到端验证（真投 mock 得到证据回执）；
> 前端 DebugPage 已改为 Agent 列表 + 投递弹层版式。以下为当时的缺口记录，保留作历史。

契约正文已存在：**[debug-send-api.md](debug-send-api.md)**（请后端按该文件实现，不要另立形状）。

### 11.1 `POST /api/dev/agents/{stage}/send` — P1

- **用途**：调试页「点我试试」（`/ui/debug`）按 agent 列出 12 个模式，给选定模式投一条**调用方自己编**的模拟数据，回执告诉你好没接、接了产出几条证据。
- **不能复用 `POST /api/ops/inject` 的实测依据**（本机后端 `:8080`）：它的 `payload.input` 由后端写死，
  `stage=monitor/mode=monitor.scan` 与 `stage=triage/mode=triage.classify` 各投一条，
  结果都是 `evidence_rows=0`、`dlq_rows=1`，DLQ 原因
  `contract_violation: 'scan' was expected … On instance['mode']: 'monitor.scan'`
  ——`payload.mode` 要短名，`input` 要满足该模式 `required_input`。
- **调用点**：`src/api/client.ts: mockSend()` ← `src/pages/DebugPage.vue`（接口缺失时按 404 走「接口未接入」分支，不伪装成功）。
- **当前兜底**：本机按契约字段造模拟输入（`src/utils/mockGen.ts`）+ 本机预校验 + 完整请求预览 + 可复制 curl。
- **就绪后要做**：`tools/api_contract_check.py` 补断言（非法 `mode` → 422；合法 → 200 且带 `case_id / evidence_rows / dlq_rows`）。前端只需 `mockSend()` 一处对齐路径，页面不改。

---

## 12. Event Bus 配置（2 个，2026-11-30 新增）—— **已实现（2026-12-02）**

> 更新：`bus_api.py` 五个端点（topology / queues / peek / PUT agents / changes）都已在 dev 集群可用，
> 形状按拆分后的 mode 粒度（12 行、命令+回程双队列）。前端 BusPage 已改成 Agent 队列列表 +
> 配置弹层并接上真接口，本机镜像 `src/data/bus-topology.ts`、`src/utils/busConfig.ts` 已删除。
> 以下原文是当时的缺口记录，保留作历史。

契约正文已写好：**[event-bus-api.md](event-bus-api.md)**（请后端按它实现，不要另立形状）。
实测：`curl http://127.0.0.1:8080/api/bus/topology` → `HTTP 404 {"detail":"Not Found"}`；
`GET /api/config` 里也没有任何 broker/队列字段（只有 `plan_mode / scan_interval_s / repro_enabled /
ticket_autocreate / nodes{…}`），所以「复用现有接口读到队列配置」这条路现在不存在。

### 12.1 `GET /api/bus/topology` — P1

- **用途**：新页 `/ui/bus`（侧栏「Event Bus」，与「点我试试」同组、紧随其后）展示每个 agent 对接消息队列的现值：
  队列名、绑到哪个交换机、绑定键、prefetch、队列 TTL、死信交换机与路由键、broker 账号。
- **语义要求**：返回 **broker 现值**（用 RabbitMQ 管理 API 读 `/api/queues`、`/api/bindings`），不是回吐仓库常量；
  读不到 broker 要回 **503**，前端才能把「读不到」和「没有配置」分开显示。
- **现在的兜底**：`src/data/bus-topology.ts` —— 逐字段抄自 `orchestrator/src/iqe_orchestrator/common/bus.py`
  （`AGENT_QUEUES` / `_queue_args` / `declare_topology`）、`tools/setup_broker.py`（账号与权限矩阵）、
  `scripts/run_local.sh`（每 stage 的账号与端口）。页面写明「来源：本机镜像（…）」，不冒充后端返回。

### 12.2 `PUT /api/bus/agents/{stage}` — P1

- **用途**：允许编辑上述字段并下发。前端已做 8 个字段的表单、与现值的逐字段差异、13 条本机校验规则
  （`src/utils/busConfig.ts`，规则取自 `bus.py` 与 `setup_broker.py` 的真实约束）与跨 agent 冲突检查。
- **实现时最容易踩的两条**（详见契约 §3）：
  1. **队列参数不可变**：`queue` / `x-message-ttl` / 死信参数的改动会撞 RabbitMQ 406 `PRECONDITION_FAILED`；
     默认不能自动删队列（会丢在途消息），要显式 `?recreate=true`，并在响应里给出会丢多少条。
  2. **改了要真的生效**：`AGENT_QUEUES` 现在是代码常量，PUT 写完 agent 行为不变。契约要求先把它挪到数据文件
     （建议 `common/data/bus-queues.json`，默认值与现常量一致）——否则接口只是写了张没人读的表。
- **调用点**：`src/api/client.ts: busTopology() / busUpdate()` ← `src/pages/BusPage.vue:138 / :234`；
  404 走「接口未接入」分支，改动只存本机草稿并给出请求预览 + curl，不伪造下发成功。
- **就绪后要做**：`tools/api_contract_check.py` 补断言（非法 `binding_key` → 422 带 `contract_errors`；
  合法 → 200 且 `requires_queue_recreate` 与实际改的字段一致；broker 不可达 → 503）。
  前端只需 `busTopology()` / `busUpdate()` 两处对齐路径，页面不改。

---

## 13. 大屏实时通道与队列水位（2 个，2026-11-30 新增）

契约正文已写好：**[bigscreen-api.md](bigscreen-api.md)**（两份前端都照它，不另立形状）。

复现下面这些实测（只读，不动 broker、不注入流量）：

```bash
curl -s localhost:8080/api/bus/queues | jq '.items | length'                 # 13；每条含 messages_ready/unacked/consumers
curl -s localhost:8080/api/bigscreen/snapshot | jq '{agents:(.agents|length), totals, e2e_avg_ms, broker_reachable}'
curl -s localhost:8080/api/bus/queues/q.agent.triage/peek | head -c 200
# WS：仓库自带 make bigscreen-probe；或 .venv/bin/python + websockets 连 ws://127.0.0.1:8080/ws/bigscreen
#   首帧 snapshot → 发 {"type":"subscribe","topics":["flow","agent_metrics","node_status"]} → 收 subscribed
#   我实测 10 秒：snapshot 1 / subscribed 1 / agent_metrics 5 / node_status 5 / ping 1 / flow 0（空闲，无流量）
#   同一套帧经 dev 代理也通：ws://127.0.0.1:5173/ws/bigscreen（vite 的 /ws 代理带 ws:true）
```

前端载体已换成 `bigscreen3d/`（分支 `feature/jsd_bigscreen_3d`，Three.js + 纯静态托管，挂在 IQE 同源子路径 `/bigscreen3d/`），
它自己的 `bigscreen3d/docs/backend-api.md` 明确复用本文的 WS 骨架；本分支那份 canvas 实现（`web-ui/bigscreen/`，
提交 `d374bfb` → `1a40757`）已移除。**大屏始终不在 `/ui` 的 13 页里、侧栏没有入口、与 SPA 互不跳转。**

实测（2026-12-01，本机 `:8080`；该进程由 **另一条分支 `feature/jsd_bigscreen_3d_bg`** 提供，工作区 `bigscreen-bg-worktree`，实现文件 `bigscreen.py` 99 行 + `bus_api.py` 736 行 + `bigscreen_hub.py`）：

- `GET /api/bus/queues` → **200**，`{vhost:"ci", collected_at, items[13]}`，13 条 = 8×`q.agent.*` + 2×`q.orch.*` + `q.dlq` + 2×`q.audit.*`；每条含 `messages_ready / messages_unacknowledged / unacked / consumers / deliver_rate / publish_rate / state / prefetch`
- `GET /api/bus/queues/q.agent.triage/peek` → **200**（1538 字节）
- `GET /api/bigscreen/snapshot` → **200**：`agents[12]`（22 个字段，含 `queue_depth/unacked/consumers/dispatch_total/rate_per_min/avg_ms/done_n/late_n/blocked_n/dlq_total/status/progress`）、`totals`、`e2e_avg_ms=2458 (n=1143)`、`broker_reachable=true`、`topology_version="2026.11.30.031104"`
- `WS /ws/bigscreen` → **握手成功**：首帧 `snapshot`；发 `subscribe` 后回 `subscribed` 且带 `server_cycles={flow_ms:1000, agent_metrics_ms:2000, ping_ms:15000}`；现场每 2s 一帧 `agent_metrics` + 一帧 `node_status`，15s 一帧 `ping`；非法帧回 `{"type":"error","code":"bad_frame"}`
- **`flow` 帧没收到**：订阅成功了但 10 秒内没有 flow 帧 —— 当时 13 条队列 `consumers` 全为 0、流水线空闲（`q.agent.monitor` 积压 4、`q.agent.triage` 积压 1）。这是**没有流量**，不是接口缺失；要看 flow 得先有 agent 在消费（他们文档给了 `POST /api/scan` / `/api/ops/inject`，并明确警告别在跑集成测试时注入——我没有注入）
- **前端已接（同日补齐）**：新增 `bigscreen3d/js/live.js` —— 同源轮询 `GET /api/bigscreen/snapshot` + `GET /api/workflows/modes`（校验 `data.js` 这份拓扑镜像有没有过期）+ `WS /ws/bigscreen`（`subscribe{topics, interval_ms:1000}`）。徽章四态「实时接口／本机镜像／接口异常／演示模拟」，`sim.js` 降级为**明确标注**的回退；实时模式下注入／毒消息／注入率／场景选择一律灰掉（大屏不再造案件）。接口就绪 ≠ 大屏变真 这句话仍然对，只是缺的那块现在补上了。
- **本分支拿不到这些接口**：`web-worktree` 与 `bigscreen-worktree` 的 orchestrator 里没有 `bus_api.py`/`bigscreen.py`（`backend` 只有更早的 `bus_api.py`，没有 `bigscreen.py`）。用 `feature/jsd_web_ui_3d` 起后端时，上面这几条仍然是 404。


### 13.1 `WS /ws/bigscreen` — P1

- **用途**：agent 间逐条数据流转（谁把哪条 case 交给谁、耗时多少）+ 负载推送，大屏中间的动画全靠它。
- **前端已按契约写好**：首帧 `subscribe`、收 `snapshot / agent_metrics / flow / dlq / ping`、回 `pong`、8s 重连；
  连不上自动退回 2s 轮询（现成接口），徽章显示「轮询 2s（WS 未接入）」，不会假装在收推送。
- **最低要求**：连上必须先发 `snapshot`（否则大屏连上后是空的）；`flow` 每帧 ≤ 50 条、每秒 1 帧；
  多前驱节点（`ticketing.create`、`reporting.case`）必须带真实 `edge_id`，这是 WS 比轮询强的关键点。
- **现在的替代做法与其局限**：用 `ci_dispatch_total{mode,stage}` 与 `ci_results_inbound_total{stage,status}`
  的增量造「命令下发 / 结果回传」条目——归因只在**唯一前驱**时给出，否则只标「编排层 → 该 agent」；
  空闲窗口没有增量时会插入带「演示」标记的动画条目。

### 13.2 `GET /api/bus/queues` — P1

- **用途**：每个 agent 的「等待处理数据量」仪表盘（`messages / unacked / consumers`），12 条 `q.agent.<stage>`
  加 `q.orch.results / q.orch.events / q.dlq`。
- **实现代价很小**：RabbitMQ management API 已有全部数字（vhost `ci`），且**应该与 §12 共用同一个 broker 客户端**
  （`GET /api/queues/ci?columns=name,messages,messages_ready,…`）。
- **语义要求**：broker 不可达回 **503**（不是 200 空数组）——前端要把「读不到」和「没有队列」分开显示；
  建议缓存 2s、单次 broker 调用超时 1.5s（大屏 2s 一轮，别把 mgmt API 打爆）。
- **已做**：另一分支在 `tools/api_contract_check.py` 里加了这批断言（13 条队列、`mode_key` 与画布逐字一致、
  flow/node_status/dlq 帧键集、peek 来源声明），另有 `make bigscreen-probe`（现场探针）与 `tests/test_bigscreen_hub.py` /
  `test_bigscreen_api.py`。我这边 `hosting_smoke.py` 加的是**挂载**断言：`/bigscreen3d → 302 → /bigscreen3d/`、
  `/bigscreen3d/` 返回大屏页、JS MIME 正确、缺失文件 404 且不回落 SPA 壳。
- **前端已接**：`bigscreen3d/js/live.js`（轮询 + WS + 徽章四态）与 `bigscreen3d/tests/live_frames.test.mjs`（`make bs3d-live`，21 条：帧解析、去重、`OUTCOME_TO_NODE` 映射、`progress` 无真值不编造、拓扑镜像过期要说出来）。
- **还证明不了的**：`flow` 帧的实盘效果。本机 `consumers=0`、空闲，10 秒只收到 `agent_metrics`/`node_status`，没有 flow 帧 —— 这是没有流量，不是接口缺失。要验 flow 得让 agent 真的消费消息（走 IQE 调试页注入，别在大屏上造）。
  在 `feature/jsd_web_ui_3d` 上照旧不能提前断言这两个接口——本分支的 orchestrator 里没有它们。

---

## 14. 任务阶段视图（`/ui/tasks`）新增缺口 — 2026-12-03

本轮只改前端，缺口单独记在 **[backend-gaps-tasks.md](backend-gaps-tasks.md)**：
`GET /api/tasks` 无 task 级阶段摘要（P0，前端靠逐条 detail + 可见区按需载入硬扛）、
`stage_runs` 无逐阶段 `input`（P0，「输入」只能给上一步 output 的近似值并明说）、
`GET /api/subtasks?task_id=` **过滤参数被静默忽略**（P1，实测返回 100 条含 5 个 task_id）、
task 级无 `workflow_key`（P1）、`/api/workflows` 不标默认流程（P2，已有 `modes.default_flow` 兜底）、
`task_id` 内嵌时间戳的格式与默认排序未写进契约（P2）。

---

## 15. 工作台上半页（便签墙 `/ui/`）新增缺口 — 2026-12-03

本轮只改前端，缺口与实测证据记在 **[backend-gaps-dashboard.md](backend-gaps-dashboard.md)**：
编排层没有一等的「agent 运行态」接口（只能借 3D 大屏的 `snapshot` wire 契约，P1）、
耗时统计 `group by stage` 缺 `mode` 维度（实测 12 个 mode 只有 8 个不同的 `avg_ms`，P1）、
`rate_per_min` 是进程内存近 60 秒派发计数且无 histogram 可算分位（P2 口径）、
`agents[].dlq_total` 读的是进程内 `ci_dlq_total`（实测恒 0）与台账 `dlq=3141` 同页并排会误导（P2 口径）、
`/api/totals` 实发 9 键但契约文档只写 5 键（P3，前端 `Totals` 类型已补可选键）、
巡检缺「最近将触发的那一条」的全局视图（P3）。
