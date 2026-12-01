# 星际驿站 3D 大屏（bigscreen3d）· 后端接口需求文档

> 版本：v1.1（2026-12-01）　状态：**后端已实现（在 `feature/jsd_bigscreen_3d_bg` 上），3D 前端已接（`js/live.js`）**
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
| 6 | 驿使投递动画（从 A 楼到 B 楼） | 逐条流转 `from_mode/to_mode/case_id/latency_ms` | ⛔ 新增 WS `flow` 帧（§4.3） | P0 |
| 7 | 驿使包裹颜色（案件场景） | case 的 `signal`（如 new_failure） | ⛔ WS `flow` 帧扩展字段 `signal`（§5.2） | P1 |
| 8 | 驿使去向（正常送达/回炉/进死信井） | 流转结果 `outcome`（ok/blocked/retryable/dlq） | ⛔ WS `flow` 帧扩展字段 `outcome`（§5.2） | P1 |
| 9 | 死信井包裹堆 + 计数 | 死信累计 + 明细 | ✅ 已有 `GET /api/totals` + `GET /api/dlq`（§2.4/2.5）；WS `dlq` 帧实时增量（§4.5） | P0 |
| 10 | 顶栏 KPI（案件/阶段执行/死信/计划数） | 五个总数 | ✅ 已有 `GET /api/totals`（§2.4） | — |
| 11 | 点击办公室 → 案件最近动态/轨迹抽屉 | 单案详情 + 阶段时间线 | ✅ 已有 `GET /api/cases/{id}` 与 `/trace`（§2.6） | — |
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

`{ "cases": 514, "stage_runs": 2642, "plans": 12, "evidence": 5051, "dlq": 33 }` → 顶栏 KPI 与死信井计数。

### 2.5 `GET /api/dlq` — 死信明细

`{ "items": [ { "id": 41, "stage": "triage", "case_id": "case-…", "reason": "contract_violation: …", "created_at": "…" } ] }` → 死信井弹层。

### 2.6 `GET /api/cases/{case_id}` 与 `GET /api/cases/{case_id}/trace` — 案件抽屉（**已存在，勿重复建设**）

- `/api/cases/{case_id}` → `{ "case": {...}, "plan": {...}, "trace": [...], "evidence": [...] }`：大屏点击办公室弹的「该楼最近案件」抽屉一次拿全。
- `/api/cases/{case_id}/trace` → `{ "items": [ { "stage": "triage", "status": "done", "latency_ms": 379, "created_at": "…" } ] }`：包裹背面印的「旅程时间线」。
- 列表过滤：`GET /api/cases?status=…&signal=…&limit=…` 已支持，活跃案件用它（`status` 取值以 `/api/stats.cases[].status` 实测为准）。

## 3. P0 新增①：`GET /api/bus/queues`（队列等待量）

大屏收件室包裹堆高度与「待办」徽章的唯一真数据源。契约与 2D 版 `bigscreen-api.md` §3 一致：

```
GET /api/bus/queues?prefix=q.agent.
→ 200 {
  "vhost": "ci",
  "collected_at": "2026-11-30T19:30:00+08:00",
  "items": [
    { "queue": "q.agent.monitor",     "messages": 7, "messages_ready": 5, "unacked": 2, "consumers": 1, "publish_rate": 0.4, "deliver_rate": 0.4 },
    { "queue": "q.agent.triage",      "messages": 3, "messages_ready": 3, "unacked": 0, "consumers": 1, … },
    … 8 条 q.agent.* …
    { "queue": "q.orch.results", … }, { "queue": "q.orch.events", … }, { "queue": "q.dlq", … },
    { "queue": "q.audit.results", … }, { "queue": "q.audit.events", … }
  ]
}
```

实现要点（2D 版已定，照抄）：

1. 上游：RabbitMQ management API `GET http://<broker>:15672/api/queues/ci?columns=…`（vhost `ci`，只读账号；**与 Event Bus 那套共用同一个 broker 客户端**）。
2. **broker 不可达必须回 503**（不是 200 空数组）——大屏要把「读不到」和「真的 0 条」分开。
3. 建议缓存 2s、单次 broker 调用超时 1.5s。
4. 查询参数 `prefix` 可选；不带则返回全部 13 条。
5. 大屏消费映射：办公室（modeKey `<stage>.<mode>`）→ 收件队列 `q.agent.<stage>`，**8 条队列对 12 间办公室，映射表见 §7**；reviewer 的 3 间闸门办公室显示同一队列深度（真实同源），脚注注明。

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
      "queue": "q.agent.triage", "queue_depth": 3, "unacked": 0, "consumers": 1,
      "dispatch_total": 18, "rate_per_min": 6.0, "avg_ms": 379.69,
      "done_n": 559, "late_n": 0, "blocked_n": 0, "dlq_total": 0,
      "status": "idle", "progress": null }
  ],
  "totals": { "cases": 514, "stage_runs": 2642, "plans": 12, "evidence": 5051, "dlq": 33 }
}
```

3D 版新增字段：agents[] 里的 `status`、`progress`（口径见 §5.1）；`queue` 直接给队列名，免得前端再拼。

### 4.2 `agent_metrics`（每 2s，同 snapshot.agents 形状，可只发变化项）

### 4.3 `flow`（每 1s 一批，逐条消息级——驿使动画的真数据）

```json
{
  "type": "flow", "ts": 1764500001200,
  "items": [
    { "ts": 1764500001180, "edge_id": "e4",
      "from_mode": "reviewer.gate1", "to_mode": "reproduction.evidence",
      "kind": "command", "case_id": "case-01M8N1…", "count": 1, "latency_ms": 412,
      "queue": "q.agent.reproduction", "routing_key": "ci.cmd.reproduction.evidence",
      "signal": "new_failure", "outcome": "ok" }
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
    "started_at": 1764500001000, "case_id": "case-01M8N1…", "last_decision": null },
  { "mode_key": "reviewer.gate1", "status": "processing", "progress": 0.5,
    "started_at": 1764500001900, "case_id": "case-01M8N1…", "last_decision": "decision==internal?" }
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

`{ "type": "dlq", "items": [ { "stage": "triage", "case_id": "…", "reason": "contract_violation: …" } ] }`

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

真源：`orchestrator/src/iqe_orchestrator/common/bus.py` 的 `AGENT_QUEUES`（队列名/绑定/prefetch）与 `setup_broker.py`。exchange：`ci.cmd` / `ci.result` / `ci.event` / `ci.dlx`（routing key 复用完整 subject）。

| 办公室 id | modeKey | stage | 收件队列（queue_in） | 发件路由（queue_out） | prefetch | 泳道 |
|---|---|---|---|---|---|---|
| a1 | monitor.scan | monitor | `q.agent.monitor` | `ci.result.monitor` | 1 | entry |
| a2 | triage.classify | triage | `q.agent.triage` | `ci.result.triage` | 4 | shared |
| a3 | reviewer.gate1 | reviewer | `q.agent.reviewer` | `ci.result.reviewer` | 4 | shared |
| a4a | remediation.fix | remediation | `q.agent.remediation` | `ci.result.remediation` | 2 | internal |
| a5a | reproduction.verify | reproduction | `q.agent.reproduction` | `ci.result.reproduction` | 4 | internal |
| a6a | reviewer.gate2 | reviewer | `q.agent.reviewer` | `ci.result.reviewer` | 4 | internal |
| a4b | reproduction.evidence | reproduction | `q.agent.reproduction` | `ci.result.reproduction` | 4 | external |
| a5b | regression.check | regression | `q.agent.regression` | `ci.result.regression` | 2 | external |
| a6c | regression.bisect | regression | `q.agent.regression` | `ci.result.regression` | 2 | external |
| a7b | ticketing.create | ticketing | `q.agent.ticketing` | `ci.result.ticketing` | 2 | external |
| a8b | reviewer.gate3 | reviewer | `q.agent.reviewer` | `ci.result.reviewer` | 4 | external |
| a9 | reporting.case | reporting | `q.agent.reporting` | `ci.result.reporting` | 2 | output |

补充事实（写后端时直接用）：

- durable 队列共 13 条：8 × `q.agent.<stage>` + `q.orch.results` + `q.orch.events` + `q.dlq` + `q.audit.results` + `q.audit.events`。
- **发件侧没有队列**：agent 把结果发布到 exchange `ci.result`，routing key `ci.result.<stage>`，由编排层 `q.orch.results` 消费（影子队列 `q.audit.*` 无消费者，`x-message-ttl` 留档）。大屏「发件室徽章」用的是计数器（§2.2），不是队列深度。
- 死信：agent 队列配 `x-dead-letter-exchange=ci.dlx`、`x-dead-letter-routing-key=ci.dlq.<stage>`，`q.dlq` 兜底。大屏死信井 = `q.dlq` 深度 + `GET /api/dlq` 明细。
- 同 stage 多办公室（reviewer×3、reproduction×2、regression×2）**共用同一收件队列**：包裹堆/徽章显示同一深度值；驿使落到哪间办公室由 case 走的分支决定（WS flow 的 `to_mode` 已给到 modeKey，前端无歧义）。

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

1. `curl -s localhost:8080/api/bus/queues | jq '.items | length'` → **13**（8 agent 队列 + 5 共享）。
2. 停 broker 后 `curl -i localhost:8080/api/bus/queues` → `503`，大屏收发室徽章显示「未接入」而非 0。
3. `websocat ws://localhost:8080/ws/bigscreen` 发 §4 subscribe 帧：1s 内收到 `snapshot`（agents[].status 存在）；2s 内收到 `node_status`。
4. `POST /api/ops/inject` 注入一轮流量后：1s 内 `flow` 帧出现带 `case_id`、`edge_id` 非空的逐条记录（多前驱节点 a7b/a9 的 edge_id 必须真实）。
5. 3D 视觉断言：数据源徽章从「演示模拟」变「实时接口」；办公室状态灯随 inject 亮起；驿使路径与 `flow.to_mode` 对应的办公室一致；死信井计数与 `GET /api/totals.dlq` 增量一致。
6. 挂载：`app.mount("/bigscreen3d", StaticFiles(directory=<bigscreen3d>, html=True))` 后，`GET /bigscreen3d/` → 200；`GET /bigscreen3d/js/scene.js` → 200。（**建议把 three.js 三件套本地化**：大屏 importmap 现指 jsdelivr CDN，内网无外网环境会 404——部署时 vendored 进静态目录并改 importmap 指向本地。）
7. 接口全绿后再往 `api_contract_check.py` 加断言（现在加了会让 `make ui-check` 红）。

## 11. 与 2D 版 bigscreen-api.md 的差异对照

| 项 | 2D 版 | 3D 版（本文） |
|---|---|---|
| WS 订阅 topics | topology / agent_metrics / flow / dlq | 多一个 **node_status** |
| WS 新帧 | — | **node_status**（状态机 + progress + last_decision） |
| flow 字段 | ts/edge_id/from_mode/to_mode/kind/count/latency_ms/case_id/queue/routing_key | 扩展 **signal**、**outcome**（P1） |
| agent 队列数量口径 | 文中写「12 条 agent 队列 + 3 条共享」（按 mode 估） | **更正为 8 条 `q.agent.<stage>` + 5 条共享 = 13**（以 bus.py 为真源） |
| 办公室 ↔ 队列 | 未给矩阵 | §7 给出 12 行完整映射矩阵 |
| 案件抽屉 | 未涉及 | 复用已有 `GET /api/cases/{id}`、`/trace`（勿重复建设） |
| 静态挂载 | `/bigscreen`（vite 构建产物 dist-bigscreen） | `/bigscreen3d`（纯静态目录，无构建；需 vendored three.js） |
| peek 禁区 | 未涉及 | 明确禁止 mgmt `get` 实现（§6.1） |

—— 以下两条协议约定与 2D 版完全一致，两边实现共用同一后端代码：队列深度接口（§3）、WS 骨架与心跳/重连/降级（§4 开头）。
