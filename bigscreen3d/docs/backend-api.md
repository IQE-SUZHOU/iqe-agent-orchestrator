# 星际驿站 3D 大屏（bigscreen3d）· 后端接口需求文档

> 版本：v1.2（2026-12-02）　状态：**后端已实现（在 `feature/jsd_bigscreen_3d_bg` 上），3D 前端已接（`js/live.js`）**
>
> ⚠️ **口径已随 case→task/subtask 重构 + agent 按 mode 拆分更新（本文各节据此改写）**：
> - 逐条流转/节点状态不再带 `case_id`，改带 **`subtask_id` + `task_id`**（`task_id` 由编排层从 PG `subtasks.task_id` 回填，查不到给 `null`，绝不拿子任务号顶替）。
> - 队列从「8 条 stage 级 `q.agent.<stage>`」拆成 **每 mode 一对**：命令队列 `q.agent.<mode_key>` + 回程队列 `q.reply.<mode_key>`（`mode_key` 是 `stage.mode` 全名，如 `q.agent.triage.classify`）。台账该有的共 **27 条**（12 命令 + 12 回程 + `q.dlq` + 2 `q.audit.*`）。
> - 单案抽屉端点 `GET /api/cases/{id}` 已改名 **`GET /api/subtasks/{id}`（含 `/trace`）**，返回体键 `case`→`subtask`。`/api/cases*` 现返回 404。
> - `GET /api/bus/queues` 响应新增 **`broker`（身份自证）与 `counts`（该有/遗留分组计数）**，用于回答「不同机器看到的队列数为什么不一样」——先对 `broker.node`，再对数字。
> 徽章四态与「无真值不编造」的实测口径见 `web-ui/docs/bigscreen-api.md`；帧解析自测：`make bs3d-live`。
> 读者：后端实现者。本文自包含：要实现哪些接口、每个字段什么口径、做完怎么验收，照做即可。
> 3D 大屏源码：`bigscreen3d/`（纯静态，Three.js r160 + 模拟引擎 `js/sim.js`，无构建步骤）。
> 2D 版大屏契约：`web-ui/docs/bigscreen-api.md`（先写的姊妹文档，本文与其复用同一套 WS 协议骨架，差异见 §11）。

---

## 0. 定位与总体结论

- 3D 大屏是**纯只读可视化**：不写入任何业务状态，全部接口都是 GET / WS 推送；同源挂在 orchestrator FastAPI（与 `/ui`、2D 版共用同一批 `/api`）。
- 大屏当前由内置**模拟引擎**驱动（12 办公室、驿使、死信井全部仿真跑动）。接后端的目标：**数据源从 sim.js 换成真接口，画面逻辑一行不改**。
- 接口总账：**已有可复用 7 组（零后端工作）+ 需新增 2 个 P0 + 2 个 P1 扩展 + 3 个 P2 可选**。
- P0 只有两条：`GET /api/bus/queues`（队列等待量）与 `WS /ws/bigscreen`（逐条流转 + 节点状态推送）。做完这两条，大屏的驿使/徽章/状态灯就全部是真数据。

## 1. 画面元素 → 数据需求 → 接口映射总表

| # | 大屏画面元素 | 需要的数据 | 来源 | 优先级 |
|---|---|---|---|---|
| 1 | 12 栋办公室（楼位/门牌/泳道分支）+ 马路走线 | `default_flow.nodes[].{id,mode,x,y}`、`edges[]` | ✅ 已有 `GET /api/workflows/modes`（§2.1） | — |
| 2 | 办公室状态灯（空闲/处理中/等待补料/拒收） | 每 modeKey 的 `status` | ⛔ 新增 WS `node_status` 帧（§4.4） | P0 |
| 3 | 处理进度柱（该办公室头顶） | `progress` 0..1 或 `started_at`（前端估算） | ⛔ 新增 WS `node_status` 帧（§4.4） | P0 |
| 4 | 收件室包裹堆高度 + 待办徽章 | `q.agent.<stage>` 的 messages/unacked/consumers | ⛔ 新增 `GET /api/bus/queues`（§3） | P0 |
| 5 | 发件室徽章（累计发件/速率） | `ci_dispatch_total{stage,mode}` 累计与 60s 增量 | ✅ 已有 `GET /api/counters`（§2.2） | — |
| 6 | 驿使投递动画（从 A 楼到 B 楼） | 逐条流转 `from_mode/to_mode/subtask_id/task_id/latency_ms` | ⛔ 新增 WS `flow` 帧（§4.3） | P0 |
| 7 | 驿使包裹颜色（案件场景） | case 的 `signal`（如 new_failure） | ⛔ WS `flow` 帧扩展字段 `signal`（§5.2） | P1 |
| 8 | 驿使去向（正常送达/回炉/进死信井） | 流转结果 `outcome`（ok/blocked/retryable/dlq） | ⛔ WS `flow` 帧扩展字段 `outcome`（§5.2） | P1 |
| 9 | 死信井包裹堆 + 计数 | 死信累计 + 明细 | ✅ 已有 `GET /api/totals` + `GET /api/dlq`（§2.4/2.5）；WS `dlq` 帧实时增量（§4.5） | P0 |
| 10 | 顶栏 KPI（案件/阶段执行/死信/计划数） | 五个总数 | ✅ 已有 `GET /api/totals`（§2.4） | — |
| 11 | 点击办公室 → 子任务最近动态/轨迹抽屉 | 单任务详情 + 阶段时间线 | ✅ 已有 `GET /api/subtasks/{id}` 与 `/trace`（§2.6） | — |
| 12 | 点击收件室 → 队列内前 N 条消息预览 | 队列 peek（只读） | ⛔ 可选 `GET /api/bus/queues/{queue}/peek`（§6.1） | P2 |
| 13 | 顶栏端到端平均时延 | case 生命周期均值 | ⛔ 可选 `/api/totals` 扩展 `e2e_avg_ms`（§6.2） | P2 |
| 14 | 无 WS 部署下的降级快照 | 一次性聚合 | ⛔ 可选 `GET /api/bigscreen/snapshot`（§6.3） | P2 |

## 2. 已有接口（直接复用，零后端工作）

以下接口已实测可用（2D 版大屏同源验证），响应形状以 orchestrator `app.py` 为真源。大屏前端接法与 2D 版一致：轮询 2s + WS 到位后以 WS 覆盖。

### 2.1 `GET /api/workflows/modes` — 拓扑真源

```json
{
  "version": "2026.11.30.031104",
  "count": 12,
  "items": [ { "mode_key": "monitor.scan", "agent": "monitor", "mode": "scan", "label": "扫描监视", "order": "1", "lane": "entry", "icon": "…", "summary": "…" } ],
  "default_flow": {
    "key": "default", "title": "…", "version": 3,
    "nodes": [ { "id": "a1", "mode": "monitor.scan", "x": 40, "y": 270, "branches": [ { "id": "b1", "field": "decision", "op": "==", "value": "internal", "fallback": false } ] } ],
    "edges": [ { "id": "e1", "from": "a1", "branch": "b1", "to": "a2" } ],
    "notes": ["…"]
  }
}
```

- 大屏消费点：12 楼位置取 `nodes[].x/y`（同 2D 版 §1），边取 `edges[]`；`version` 显示在数据源徽章。
- 注意：**大屏不从本地编拓扑**，接口 404 时才降级到 `js/data.js` 的 MIRROR 镜像，并标「本机镜像」。

### 2.2 `GET /api/counters` — Prometheus 文本

关键指标：`ci_dispatch_total{stage,mode}`、`ci_results_inbound_total{stage,status}`、`ci_dlq_total{stage}`。
大屏消费点：发件室徽章累计值与速率（最近 60s 增量 ÷ 覆盖分钟数，采样环）；死信增量。

### 2.3 `GET /api/stats` — stage 级完成/迟到/阻塞/均耗时

`{ "stages": [ { "stage": "triage", "status": "done", "n": 559, "avg_ms": 379.69 } ], "cases": [ { "status": "open", "signal": "new_failure", "plan_source": "llm", "n": 12 } ] }`
注意：读数按 stage 计，同 stage 多 mode（gate1/2/3 共用 reviewer）读数相同——大屏脚注已写明。

### 2.4 `GET /api/totals` — 五个总数

`{ "cases": 630, "subtasks": 630, "tasks": 503, "stage_runs": 2852, "plans": 627, "evidence": 5752, "dlq": 2488 }` → 顶栏 KPI 与死信井计数。**重构后新增 `subtasks`/`tasks` 两个键**：`cases` 与 `subtasks` 同值（历史别名，保留兼容），顶栏「子任务总数」读 `subtasks`、「任务数」读 `tasks`（旧后端无 `tasks` 时前端显示「—」而非 0）。

### 2.5 `GET /api/dlq` — 死信明细

`{ "items": [ { "id": 41, "stage": "triage", "subtask_id": "task_…", "reason": "contract_violation: …", "created_at": "…" } ] }` → 死信井弹层（`/api/dlq` 每行给 `subtask_id`，不再给 `case_id`）。

### 2.6 `GET /api/subtasks/{subtask_id}` 与 `GET /api/subtasks/{subtask_id}/trace` — 子任务抽屉（**已存在，勿重复建设**）

> 旧名 `/api/cases/{case_id}` 已随 case→task/subtask 重构删除，现返回 404；大屏/前端一律改读 subtasks。

- `/api/subtasks/{subtask_id}` → `{ "subtask": {...}, "plan": {...}, "trace": [...], "evidence": [...] }`：大屏点击办公室弹的「该楼最近子任务」抽屉一次拿全。
- `/api/subtasks/{subtask_id}/trace` → `{ "items": [ { "stage": "triage", "mode": "classify", "status": "done", "latency_ms": 379, "started_at": "…", "finished_at": "…" } ] }`：包裹背面印的「旅程时间线」（按 stage+mode 记录，不再是裸 stage）。
- 列表过滤：`GET /api/subtasks?status=…&signal=…&limit=…` 已支持，每行含 `subtask_id`/`task_id`/`status`/`signal`/`progress`；另有 `GET /api/tasks`、`GET /api/tasks/{task_id}` 按任务聚合。

## 3. P0 新增①：`GET /api/bus/queues`（队列等待量）

大屏收件室包裹堆高度与「待办」徽章的唯一真数据源。契约与 2D 版 `bigscreen-api.md` §3 一致：

```
GET /api/bus/queues?prefix=q.agent.
→ 200 {
  "vhost": "ci",
  "collected_at": 1764500000000,                 // 毫秒时间戳（前端算「几秒前」）
  "config_source": ".plans/bus-queues.json",      // 该有清单的出处
  "broker": {                                     // ★ 身份自证：数字对不上先对这里
    "node": "rabbit@67c795e2541b", "identity_source": "cluster_name",
    "cluster_name": "rabbit@67c795e2541b", "mgmt_url": "http://127.0.0.1:15673",
    "vhost": "ci", "account": "ci_orch", "rabbitmq_version": "4.0.5",
    "same_host_as_amqp": true
  },
  "counts": {                                     // ★ 分组计数：区分「该有」与「环境遗留」
    "total": 39, "expected": 27, "expected_total": 27, "missing": [],
    "unexpected": ["q.agent.monitor", "q.orch.results", …],
    "by_category": { "agent_cmd": 12, "agent_reply": 12, "dlq": 1, "audit": 2,
                     "legacy_stage": 8, "stale_mode": 2, "legacy_orch": 2 },
    "consistency": "ok"
  },
  "items": [
    { "name": "q.agent.triage.classify", "queue": "q.agent.triage.classify",
      "category": "agent_cmd", "expected": true,
      "messages": 3, "messages_ready": 3, "unacked": 0, "consumers": 1,
      "publish_rate": 0.4, "deliver_rate": 0.4 },
    { "name": "q.reply.triage.classify", "category": "agent_reply", "expected": true, … },
    … 每 mode 一对，共 12 命令 + 12 回程 …
    { "name": "q.dlq", "category": "dlq", "expected": true, … },
    { "name": "q.audit.results", "category": "audit", "expected": true, … },
    { "name": "q.agent.monitor", "category": "legacy_stage", "expected": false,
      "note": "旧 stage 级遗留" }                 // 遗留队列：expected=false，不计入该有数
  ]
}
```

实现要点（2D 版已定，照抄）：

1. 上游：RabbitMQ management API `GET http://<broker>:15672/api/queues/ci?columns=…`（vhost `ci`，只读账号；**与 Event Bus 那套共用同一个 broker 客户端**）。
2. **broker 不可达必须回 503**（不是 200 空数组）——大屏要把「读不到」和「真的 0 条」分开。
3. 建议缓存 2s、单次 broker 调用超时 1.5s。
4. 查询参数 `prefix` 可选；不带则返回该 vhost 全部队列（台账该有 27 条，环境里可能还挂着旧 stage 级/编排层遗留队列，用 `counts.unexpected` 如实列出，不隐藏）。
5. 大屏消费映射：办公室（modeKey `<stage>.<mode>`）→ **收件队列 `q.agent.<mode_key>`、回程队列 `q.reply.<mode_key>`（一 mode 一对，不再是同 stage 共用）**，映射表见 §7。12 间办公室对 12 条命令队列，深度各自独立。

## 4. P0 新增②：`WS /ws/bigscreen`（实时推送）

协议骨架沿用 2D 版（前端 2D/3D 共用一套实现思路，字段 **snake_case**）：

- 端点：`ws://<host>/ws/bigscreen`（同源、无鉴权；出内网再加 `?token=`）。
- 客户端首帧：`{ "type": "subscribe", "topics": ["topology", "agent_metrics", "flow", "node_status", "dlq"], "interval_ms": 2000 }`（3D 版比 2D 多订一个 `node_status`）。
- 服务端**必须先回一帧 `snapshot`**；心跳 15s `{"type":"ping"}` ↔ `{"type":"pong"}`；`{"type":"error","code":"broker_unreachable",…}` 时大屏数据源徽章切「异常」。
- 断线客户端 8s 自动重连；重连后服务端再发 `snapshot`。
- 频率：`flow` 每 1s 一批、单帧 ≤ 50 条；`agent_metrics`/`node_status` 每 2s；超量丢弃并计数。

### 4.1 `snapshot`（首帧，含全量字段）

```json
{
  "type": "snapshot", "ts": 1764500000000,
  "topology_version": "2026.11.30.031104",
  "agents": [
    { "mode_key": "triage.classify", "agent": "triage", "mode": "classify", "label": "分诊归因", "order": "2", "lane": "shared",
      "queue": "q.agent.triage.classify", "reply_queue": "q.reply.triage.classify",
      "queue_depth": 3, "unacked": 0, "consumers": 1, "reply_depth": 0, "reply_consumers": 1,
      "dispatch_total": 18, "rate_per_min": 6.0, "avg_ms": 379.69,
      "done_n": 559, "late_n": 0, "blocked_n": 0, "dlq_total": 0,
      "status": "idle", "progress": null, "subtask_id": null, "task_id": null }
  ],
  "totals": { "cases": 630, "subtasks": 630, "tasks": 503, "stage_runs": 2852, "plans": 627, "evidence": 5752, "dlq": 2488 }
}
```

3D 版新增字段：agents[] 里的 `status`、`progress`（口径见 §5.1）；`queue`/`reply_queue` 直接给 mode 级队列全名（`q.agent.<mode_key>` / `q.reply.<mode_key>`），免得前端再拼；`subtask_id`/`task_id` 为当前在办归属（无则 `null`）。

### 4.2 `agent_metrics`（每 2s，同 snapshot.agents 形状，可只发变化项）

### 4.3 `flow`（每 1s 一批，逐条消息级——驿使动画的真数据）

```json
{
  "type": "flow", "ts": 1764500001200,
  "items": [
    { "ts": 1764500001180, "edge_id": "e4",
      "from_mode": "reviewer.gate1", "to_mode": "reproduction.evidence",
      "kind": "command", "subtask_id": "task_…_695d4a82", "task_id": "task_…_4e7d2845",
      "count": 1, "latency_ms": 412,
      "queue": "q.agent.reproduction.evidence", "routing_key": "ci.cmd.reproduction.evidence",
      "signal": "new_failure", "scenario_hint": "external", "outcome": "ok" }
  ]
}
```

字段口径：

| 字段 | 口径 |
|---|---|
| `kind` | `command` = 编排层经 `ci.cmd.<stage>.<action>` 下发；`result` = agent 经 `ci.result.<stage>` 回 `q.orch.results`；`event` = `ci.event.*` 或死信投递 |
| `edge_id` | `default_flow.edges[].id`。**多前驱节点（a7b、a9）必须给真实 edge_id**——这是 WS 比轮询强的核心点 |
| `latency_ms` | 上一跳发出 → 本跳被消费（信封时间戳相减） |
| `queue` | 本跳落点的队列名（§7 矩阵） |
| `routing_key` | 实际路由键（command 才有） |
| `signal` | case 的 signal（P1 扩展，P0 可先不给 → 前端按泳道默认色） |
| `outcome` | `ok` / `blocked`（gate 拦下等待）/ `retryable`（回炉重跑）/ `dlq`（进死信井）（P1 扩展） |

### 4.4 `node_status`（**3D 版新增帧**，12 间办公室状态灯与进度柱）

```json
{ "type": "node_status", "ts": 1764500002400, "items": [
  { "mode_key": "remediation.fix", "status": "processing", "progress": null,
    "started_at": 1764500001000, "subtask_id": "task_…_695d4a82", "task_id": "task_…_4e7d2845", "last_decision": null },
  { "mode_key": "reviewer.gate1", "status": "processing", "progress": 0.5,
    "started_at": 1764500001900, "subtask_id": "task_…_695d4a82", "task_id": "task_…_4e7d2845", "last_decision": "decision==internal?" }
] }
```

状态机（编排层只需在事件点上报，前端处理其余）：

| status | 触发事件 | 前端表现 |
|---|---|---|
| `idle` | 队列空 & 无在跑任务 | 状态灯暗、进度柱清零 |
| `processing` | 从 `q.agent.<stage>` 取到消息开始执行 | 状态灯亮、进度柱推进 |
| `blocked` | 结果回传 `status=blocked`（gate 拦截/等待补料） | 黄色闪烁、包裹悬停门口 |
| `error` | 结果回传失败 / 死信投递 | 红色、驿使押送进死信井 |

字段口径：

- `progress`：**允许恒为 `null`**——真实 agent 是异步任务没有进度回调；前端用 `started_at` + 该节点标称时长做匀速估计（`js/data.js` NODES 有 `dur`），后端能给就优先用后端的。
- `last_decision`：gate 节点当前正在判定的分支条件文案（如 `decision==internal`），取自 plan 的 branch；非 gate 节点为 null。用于门牌下的浮层字幕。
- 推送节奏：状态变化即时推 + 每 2s 全量兜底（防止丢帧）。

### 4.5 `dlq`（新增死信增量推）

`{ "type": "dlq", "items": [ { "stage": "triage", "subtask_id": "…", "task_id": "…", "reason": "contract_violation: …" } ] }`

## 5. P1 扩展（在 P0 之上加字段，不改协议）

1. **`flow.signal`**：信封里已有 case 上下文，把 case 的 signal 带上（如 `new_failure`）。大屏驿使包裹按 signal 染色（与 `js/data.js` SCENARIOS 色表对应：external/internal/known/infra 四类）；给不出就传 `null`，前端按泳道默认色渲染。
2. **`flow.outcome`**：该条流转的即时结果。`retryable`（回炉）会驱动「高架琥珀滑索把包裹送回上游」的动画；`dlq` 驱动驿使改道死信井。这两条是 3D 版独有的视觉语义。
3. `node_status.progress` 真实化（可选）：若编排层能从 agent 的 LangGraph checkpoint 里拿到阶段步数，可给 0..1 的真值。

## 6. P2 可选增强

1. **`GET /api/bus/queues/{queue}/peek?limit=10`** — 点击收件室看队列前 N 条信封预览。
   ⚠️ **禁止用 RabbitMQ management 的 `GET /api/queues/<vhost>/<name>/get` 实现**：那会真的取走消息（即使 requeue 也会破坏顺序/触发 redelivered 标记）。正确做法：编排层在 `dispatch` 时把信封摘要（case_id/stage/mode/ts）登记进内存环（每队列 ≤ 50 条）或 PG `stage_runs` 的 pending 行，peek 读这份登记。
2. **`/api/totals` 扩展 `e2e_avg_ms`**：案件从进队到关单的平均生命周期（PG `cases` 表 `created_at` → 关单时间，或 `trace` 各段求和）。大屏顶栏「端到端时延」目前标注「演示值」，真值到位即替换。
3. **`GET /api/bigscreen/snapshot`**：把 §4.1 snapshot 用 HTTP 回一遍（无 WS 部署/回归冒烟用）。字段同名。

## 7. 队列拓扑矩阵（实现 §3/§4 直接抄的对照表）

真源：`orchestrator/src/iqe_orchestrator/common/bus_config.py`（每 mode 的 `cmd_queue`=`q.agent.<mode_key>`、`reply_queue`=`q.reply.<mode_key>`、`cmd_binding_key`=`ci.cmd.<mode_key>`、`reply_binding_key`=`ci.result.<mode_key>`）与 `.plans/bus-queues.json` 台账。exchange：`ci.cmd` / `ci.result` / `ci.event` / `ci.dlx`。**agent 已按 mode 拆分，下表「收件队列」为 mode 级全名（不再是 stage 级共用）**。

| 办公室 id | modeKey | stage | 命令队列（cmd_queue） | 回程队列（reply_queue） | 命令路由（cmd binding） | prefetch | 泳道 |
|---|---|---|---|---|---|---|---|
| a1 | monitor.scan | monitor | `q.agent.monitor.scan` | `q.reply.monitor.scan` | `ci.cmd.monitor.scan` | 1 | entry |
| a2 | triage.classify | triage | `q.agent.triage.classify` | `q.reply.triage.classify` | `ci.cmd.triage.classify` | 4 | shared |
| a3 | reviewer.gate1 | reviewer | `q.agent.reviewer.gate1` | `q.reply.reviewer.gate1` | `ci.cmd.reviewer.gate1` | 4 | shared |
| a4a | remediation.fix | remediation | `q.agent.remediation.fix` | `q.reply.remediation.fix` | `ci.cmd.remediation.fix` | 2 | internal |
| a5a | reproduction.verify | reproduction | `q.agent.reproduction.verify` | `q.reply.reproduction.verify` | `ci.cmd.reproduction.verify` | 4 | internal |
| a6a | reviewer.gate2 | reviewer | `q.agent.reviewer.gate2` | `q.reply.reviewer.gate2` | `ci.cmd.reviewer.gate2` | 4 | internal |
| a4b | reproduction.evidence | reproduction | `q.agent.reproduction.evidence` | `q.reply.reproduction.evidence` | `ci.cmd.reproduction.evidence` | 4 | external |
| a5b | regression.check | regression | `q.agent.regression.check` | `q.reply.regression.check` | `ci.cmd.regression.check` | 2 | external |
| a6c | regression.bisect | regression | `q.agent.regression.bisect` | `q.reply.regression.bisect` | `ci.cmd.regression.bisect` | 2 | external |
| a7b | ticketing.create | ticketing | `q.agent.ticketing.create` | `q.reply.ticketing.create` | `ci.cmd.ticketing.create` | 2 | external |
| a8b | reviewer.gate3 | reviewer | `q.agent.reviewer.gate3` | `q.reply.reviewer.gate3` | `ci.cmd.reviewer.gate3` | 4 | external |
| a9 | reporting.subtask | reporting | `q.agent.reporting.subtask` | `q.reply.reporting.subtask` | `ci.cmd.reporting.subtask` | 2 | output |

补充事实（写后端时直接用）：

- 台账该有的 durable 队列共 **27 条**：12 × `q.agent.<mode_key>`（命令）+ 12 × `q.reply.<mode_key>`（回程）+ `q.dlq` + `q.audit.results` + `q.audit.events`。broker 上若还多出 `q.agent.<stage>`（旧 stage 级）、`q.orch.results`/`q.orch.events`（旧编排层队列）等，属**环境遗留**，`counts.expected=false` 如实标出，不计入「该有数」。
- **回程有独立队列**：agent 把结果发布到 exchange `ci.result`，routing key `ci.result.<mode_key>`，落到该 mode 的 `q.reply.<mode_key>` 由编排层消费（旧 `q.orch.results` 已废弃，仅在遗留环境可见）。影子队列 `q.audit.*` 无消费者、`x-message-ttl` 留档。大屏「发件室徽章」用的是计数器（§2.2），回程堆积看 `q.reply.<mode_key>` 深度。
- 死信：agent 队列配 `x-dead-letter-exchange=ci.dlx`、`x-dead-letter-routing-key=ci.dlq.<stage>`，`q.dlq` 兜底。大屏死信井 = `q.dlq` 深度 + `GET /api/dlq` 明细。
- **同 stage 多办公室（reviewer×3、reproduction×2、regression×2）已拆成各自独立的 mode 队列**：每间办公室的包裹堆/徽章读自己的 `q.agent.<mode_key>` 深度，互不串数；驿使落到哪间由 WS flow 的 `to_mode`（modeKey）决定，前端无歧义。

## 8. 实现路径建议

数据分三层，各覆盖一块，别造第二份计数：

| 层 | 来源 | 覆盖 |
|---|---|---|
| Broker 侧 | RabbitMQ mgmt API（15672，只读账号） | 队列深度/unacked/consumers/速率（§3、§4.1 的 queue_* 字段） |
| 编排层内存/埋点 | dispatch / result / 死信钩子（`bus.py` publish、`dispatch.py` 消费回调处） | `flow` 逐条、`node_status` 状态机、`dlq` 增量、peek 登记 |
| PG 真相源 | `cases` / `stage_runs` / `plans` 表 | totals、案件抽屉、trace 回放、e2e 均值 |

最小实现顺序：

1. `GET /api/bus/queues`（半天：复用现有 broker 客户端 + mgmt 查询 + 2s 缓存 + 503 语义）。
2. WS 端点 + 广播器（FastAPI `websocket`；`flow`/`node_status` 先接编排层钩子，没有钩子的字段先 null）。
3. `snapshot` 聚合 §2 已有数据（totals/stats/counters 内部函数直接调，别 HTTP 自调）。
4. P1 扩展字段（signal/outcome 从信封与 result 状态取）。
5. P2 按需。

## 9. 大屏前端接入与降级约定（写后端时别破坏）

- 接法：`bigscreen3d/js/` 新增 `live.js`（LiveFeed：轮询 + WS），`sim.js` 保留为演示引擎。live 数据可用 → 画面按真数据驱动；不可用 → sim 继续，数据源徽章标「演示模拟」。
- **null 语义**：取不到的数值一律 `null` → 界面显示「未接入」，绝不补 0；演示值必须显式带「演示」标记。
- snake_case 优先，camelCase 兼容（2D 版 `live.ts` 的 normalize 逻辑可直接搬）。
- 深链不受影响：`?focus=<nodeId>`、`?view=orbit|top|follow|cine`、`?quality=high|medium|low`。
- 大屏无鉴权：只在内网/演示机开；出内网加 token 或反代白名单（§4 首段留了位置）。

## 10. 验收清单（后端做完照此打勾）

1. `curl -s localhost:8080/api/bus/queues | jq '.counts.expected, .counts.total, .broker.node'` → **该有 27**、总量随环境遗留浮动（本机 39）、`broker.node` 非空。断言读的是 `.counts.expected`（台账口径），不是 `.items | length`（含遗留，不同机器不等）。
2. 停 broker 后 `curl -i localhost:8080/api/bus/queues` → `503`，大屏收发室徽章显示「未接入」而非 0。
3. `websocat ws://localhost:8080/ws/bigscreen` 发 §4 subscribe 帧：1s 内收到 `snapshot`（agents[].status 存在）；2s 内收到 `node_status`。
4. `POST /api/ops/inject` 注入一轮流量后：1s 内 `flow` 帧出现带 `subtask_id`（`task_id` 待 PG 回填，首帧可能为 `null`）、`edge_id` 非空的逐条记录（多前驱节点 a7b/a9 的 edge_id 必须真实）。
5. 3D 视觉断言：数据源徽章从「演示模拟」变「实时接口」；办公室状态灯随 inject 亮起；驿使路径与 `flow.to_mode` 对应的办公室一致；死信井计数与 `GET /api/totals.dlq` 增量一致。
6. 挂载：`app.mount("/bigscreen3d", StaticFiles(directory=<bigscreen3d>, html=True))` 后，`GET /bigscreen3d/` → 200；`GET /bigscreen3d/js/scene.js` → 200。（**建议把 three.js 三件套本地化**：大屏 importmap 现指 jsdelivr CDN，内网无外网环境会 404——部署时 vendored 进静态目录并改 importmap 指向本地。）
7. 接口全绿后再往 `api_contract_check.py` 加断言（现在加了会让 `make ui-check` 红）。

## 11. 与 2D 版 bigscreen-api.md 的差异对照

| 项 | 2D 版 | 3D 版（本文） |
|---|---|---|
| WS 订阅 topics | topology / agent_metrics / flow / dlq | 多一个 **node_status** |
| WS 新帧 | — | **node_status**（状态机 + progress + last_decision） |
| flow 字段 | ts/edge_id/from_mode/to_mode/kind/count/latency_ms/subtask_id/task_id/queue/routing_key | 扩展 **signal**、**scenario_hint**、**outcome** |
| agent 队列数量口径 | 早期按 mode 估 | **按 mode 拆分：12 `q.agent.<mode_key>` + 12 `q.reply.<mode_key>` + `q.dlq` + 2 `q.audit.*` = 27 该有**（以 bus_config.py / `.plans/bus-queues.json` 为真源，遗留队列另计） |
| 办公室 ↔ 队列 | 未给矩阵 | §7 给出 12 行完整映射矩阵 |
| 子任务抽屉 | 未涉及 | 复用已有 `GET /api/subtasks/{id}`、`/trace`（case→subtask 改名后，勿重复建设） |
| 静态挂载 | `/bigscreen`（vite 构建产物 dist-bigscreen） | `/bigscreen3d`（纯静态目录，无构建；需 vendored three.js） |
| peek 禁区 | 未涉及 | 明确禁止 mgmt `get` 实现（§6.1） |

—— 以下两条协议约定与 2D 版完全一致，两边实现共用同一后端代码：队列深度接口（§3）、WS 骨架与心跳/重连/降级（§4 开头）。
