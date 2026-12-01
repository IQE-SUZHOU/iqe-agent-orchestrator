# 大屏后端接口契约（`GET /api/bus/queues` + `WS /ws/bigscreen`）

> **状态（2026-12-01 二次复核）：后端已实现（实现不在这两条大屏/web 分支上）；3D 大屏已经接上了 —— `bigscreen3d/js/live.js`。**
> - 11-30 实测当时是 404 / 握手失败；12-01 实测 `:8080`（进程来自分支 `feature/jsd_bigscreen_3d_bg`）：
>   `GET /api/bus/queues` **200**（13 条队列，含 `messages_ready/unacked/consumers/deliver_rate`）、
>   `GET /api/bigscreen/snapshot` **200**（12 agents + totals + `e2e_avg_ms`）、`WS /ws/bigscreen` **握手成功**
>   （首帧 `snapshot`，`agent_metrics`/`node_status` 每 2s，15s `ping`）。逐条证据见 [backend-api-gaps.md §13](backend-api-gaps.md)。
> - 仍然成立的事实：本分支 orchestrator 里**没有** `bus_api.py`/`bigscreen.py`（用本分支自己起后端仍是 404；
>   `:8080` 那个进程来自 `feature/jsd_bigscreen_3d_bg`，但它托管的 `IQE_WEB_DIST` 指向我这边的 `web-ui/dist`）。
> - 已经变了的事实（同日）：`bigscreen3d/js/live.js` 有 `fetch` + `WebSocket` 了 —— 同源轮询
>   `GET /api/bigscreen/snapshot`、`GET /api/workflows/modes`（校验本机拓扑镜像）+ `WS /ws/bigscreen`，
>   顶栏徽章四态「实时接口／本机镜像／接口异常／演示模拟」。浏览器实测（CDP，非虚拟时间）：徽章「实时接口」，
>   `agent 12/12 · cases 1238 · dlq 57 · topology 2026.11.30.031104 · broker 可达`，
>   办公室行显示 `q.agent.monitor · ready 1 · unacked 0 · consumers 0 · 下发 137 · 完成 647 · 迟到 1 · 阻塞 26`。
>   帧解析与「后端没给真值就不许编」的规矩由 `make bs3d-live` 自测（21 条，不连后端、不碰 broker）。
> 本文保留成**大屏共用的接口契约**。现役实现是分支 `feature/jsd_bigscreen_3d` 里的 `bigscreen3d/`
> （Three.js 场景 + 纯静态托管，挂在 IQE 同源子路径 `/bigscreen3d/`；它自己的 `bigscreen3d/docs/backend-api.md` 明确写了「复用本文的 WS 协议骨架」）。
> 被移除的 canvas 版（`web-ui/bigscreen/`，提交 `d374bfb` → `1a40757`）当年就是照本文写的；后端按本文实现，两份前端都不用改形状。

## 0. 一页速览：哪些数据已经有，哪些缺

> ⚠️ 下表「状态」列写的是**本分支**能用到的东西。「另一分支」= `feature/jsd_bigscreen_3d_bg`（当前 `:8080` 的进程）。
> 3D 大屏 `bigscreen3d/` 已接上真接口（`js/live.js`）；连不上时才会退回 `sim.js`，且徽章必须写「演示模拟」。
> 换句话说：现在屏上的数字**默认是真值**，徽章说什么就是什么，不再靠读者自己猜。


| 大屏上的内容 | 现在的真数据源 | 状态 |
|---|---|---|
| 12 agent 拓扑（12 节点 / 13 边 / 分支条件 `decision==internal` 等） | `GET /api/workflows/modes` → `default_flow.nodes / edges / notes` | ✅ 已用现成接口（拓扑**取自 workflow 编排**，前端不自己编） |
| 每个 agent 处理速度（条/分钟） | `GET /api/counters` 里 `ci_dispatch_total{mode,stage}` 两次轮询的差 ÷ 时间 | ✅ 真数据（轮询窗口 = 2s） |
| 完成 / 迟到 / 阻塞 / 平均耗时 | `GET /api/stats` → `stages[].{status,n,avg_ms}` | ✅ 真数据（**按 stage 计**，同 stage 的多模式共用读数，已在页面上写明） |
| 已下发累计 / 死信累计 | `ci_dispatch_total`、`ci_dlq_total{stage}` | ✅ 真数据 |
| 案例 / 阶段执行 / 证据 / 死信总数 | `GET /api/totals` | ✅ 真数据 |
| 死信明细（stage / reason / case） | `GET /api/dlq` | ✅ 真数据 |
| **agent 间逐条实时流转**（哪条 case 从谁到谁、耗时多少） | 另一分支的 `WS /ws/bigscreen` `flow` 帧（本机空闲时收不到 flow 帧 = 没有流量，不是缺接口） | ✅ 前端已接（`live.js` 消费 `flow`：驿使 + 事件流）。注意后端口径：`command` 帧的 `from_mode` 是**上一跳的 mode_key**，首跳恒为 `orchestrator`，所以 3D 里首跳驿使从街尾「编排层驿站」进来（几何是本机约定，事件来自后端） |
| **每个 agent 等待处理数据量**（队列深度 / unacked / consumers） | 另一分支的 `agent_metrics` 帧 + `GET /api/bus/queues`（13 条队列真值，本机实测 ready 4→1 / unacked 0 / consumers 0） | ✅ 前端已接（`live.js`）。抽屉里多了一块「Broker 真值」，共用队列会写明（三个 reviewer 闸门共用 `q.agent.reviewer`）；读不到写「—」，不补 0 |

## 1. 这份契约是怎么被前端消费的（原 canvas 载体已移除，留作对照）

> 下面这份 `web-ui/bigscreen/` 已于 2026-12-01 从本分支移除。保留这段是说明契约的用法：轮询 2s、WS 到位后覆盖、
> 读不到写「未接入」。现役载体 `bigscreen3d/`（分支 `feature/jsd_bigscreen_3d`）消费的接口与调用节奏完全相同。

```
web-ui/bigscreen/
  index.html                  独立入口（标题、无 router、无 Naive UI）
  vite.config.ts              独立配置：base=/bigscreen/、port 5174、/api 与 /ws 代理到 :8080
  src/App.vue                 布局 + 轮询(2s) + WS 编排 + 「演示补位」开关
  src/live.ts                 真接口调用 + Prometheus 计数解析 + WS 客户端 + 演示补位
  src/topology.ts             default_flow → 三维布局（含接口不可用时的本机镜像兜底）
  src/engine3d.ts             自写透视投影/画家算法/粒子（无 three.js 等外部依赖）
  src/components/             TopologyStage(3D 画布) / AgentRail(12 组双仪表) / FlowTicker / ThroughputChart
```

- 仪表刻度：等待量 40 条顶格、处理速度 20 条/分钟顶格（`AgentRail.vue` 顶部常量，后端给出真实水位后可调）。
- WS 帧字段**接受 snake_case 与 camelCase 两种**（`live.ts` 里 `normalizeAgentItem` / `normalizeFlowItem` 归一化），后端按现有 HTTP 接口的 snake_case 写就行。

## 2. `WS /ws/bigscreen`（agent 间实时流转 + 负载推送）

**端点**：`ws://<host>/ws/bigscreen`（同源，无鉴权；若大屏要出内网，加 `?token=` 或子协议，见 §8）。

**客户端首帧**（已实现）：

```json
{ "type": "subscribe", "topics": ["topology", "agent_metrics", "flow", "dlq"], "interval_ms": 2000 }
```

**服务端必须首帧回 `snapshot`**（否则大屏连上后是空的）：

```json
{
  "type": "snapshot",
  "ts": 1764500000000,
  "topology_version": "2026.11.30.031104",
  "agents": [
    {
      "mode_key": "triage.classify", "agent": "triage", "mode": "classify",
      "label": "分诊归因", "order": "2", "lane": "shared",
      "queue": "q.agent.triage",
      "queue_depth": 7, "unacked": 2, "consumers": 1,
      "dispatch_total": 18, "rate_per_min": 6.0, "avg_ms": 379.69,
      "done_n": 559, "late_n": 0, "blocked_n": 0, "dlq_total": 18
    }
  ],
  "totals": { "cases": 514, "stage_runs": 2642, "plans": 12, "evidence": 5051, "dlq": 33 }
}
```

**`agent_metrics`**（每 2s，字段同上，可只发变化的 agent）。

**`flow`**（每 1s 一批，**逐条消息级**，这是大屏中间那片「数据在流动」的真正来源）：

```json
{
  "type": "flow",
  "ts": 1764500001200,
  "items": [
    {
      "ts": 1764500001180, "edge_id": "e4",
      "from_mode": "reviewer.gate1", "to_mode": "reproduction.evidence",
      "kind": "command", "case_id": "case-01M8N1…", "count": 1,
      "latency_ms": 412, "queue": "q.agent.reproduction",
      "routing_key": "ci.cmd.reproduction.evidence"
    },
    {
      "ts": 1764500001198, "edge_id": "e8",
      "from_mode": "reproduction.evidence", "to_mode": "regression.check",
      "kind": "result", "case_id": "case-01M8N1…", "count": 1, "latency_ms": 679
    }
  ]
}
```

字段口径（务必按此实现，前端不做二次猜测）：

| 字段 | 口径 |
|---|---|
| `kind` | `command` = 编排层经 `ci.cmd.<stage>.<action>` 下发；`result` = agent 经 `ci.result.<stage>` 回传到 `q.orch.results`；`event` = `ci.event.*` 事件或死信投递 |
| `edge_id` | `default_flow.edges[].id`（`e1…e13`）。**多前驱的节点必须给真实 `edge_id`**——这正是 WS 比轮询强的地方：轮询时前端不敢归因（见 §0 末两行） |
| `latency_ms` | 该条消息从上一跳发出到本跳被消费的耗时（信封里已有时间戳可用） |
| `count` | 同一 case 的批量条数，默认 1 |

**`dlq`**：新增死信时推 `{ "type": "dlq", "items": [ { "stage": "triage", "case_id": "…", "reason": "contract_violation: …" } ] }`。

**心跳**：服务端每 15s 发 `{"type":"ping"}`，客户端回 `{"type":"pong"}`（已实现）。
**错误**：`{"type":"error","code":"broker_unreachable","message":"…"}`——收到后前端把数据源徽章切成「异常」，不会假装还在收数。
**频率与体量**：`flow` 每帧 ≤ 50 条、每秒 1 帧；`agent_metrics` 每 2s；超出就丢弃并计数，别把大屏拖成瓶颈。
**断线**：客户端 8s 自动重连（已实现）；服务端重连后必须再发一次 `snapshot`。

## 3. `GET /api/bus/queues`（每个 agent 的等待处理数据量）

大屏「等待量」仪表目前唯一缺的真数据。**实现代价很小**：RabbitMQ management API 已有全部数字。

```
GET /api/bus/queues?prefix=q.agent.
→ 200 {
  "vhost": "ci",
  "collected_at": "2026-11-30T19:30:00+08:00",
  "items": [
    { "queue": "q.agent.monitor", "messages": 7, "messages_ready": 5, "unacked": 2,
      "consumers": 1, "publish_rate": 0.4, "deliver_rate": 0.4 },
    … 12 条 agent 队列 + q.orch.results / q.orch.events / q.dlq …
  ]
}
```

- 上游：`GET http://<broker>:15672/api/queues/ci?columns=name,messages,messages_ready,message_stats.deliver_get_details.rate,message_stats.publish_details.rate,consumer_details`（vhost `ci`；只读账号，权限复用 Event Bus 那套，见 `docs/event-bus-api.md` §4——**两个接口应该共用同一个 broker 客户端**）。
- 前端读取的字段：`queue`、`messages`（映射到仪表的「等待量」）、`unacked`、`consumers`；按 `queue == q.agent.<stage>` 对齐到 12 个 agent。
- **broker 不可达必须回 503**（不是 200 空数组）：前端要把「读不到」和「没有配置」分开显示，前者显示「未接入」并保留错误文案。
- 建议缓存 2s、单次 broker 调用超时 1.5s——大屏 2s 一轮，别把 mgmt API 打爆。

## 4. 可选：`GET /api/bigscreen/snapshot`（没有 WS 时的降级）

一次性把 §2 的 `snapshot` 内容用 HTTP 回一遍，字段同名。用途：无 WS 的部署、回归测试、给 `hosting_smoke` 加断言。前端已能同时吃两种（WS 到位就用 WS，否则继续轮询现成接口）。

## 5. 口径与「不许装成真数据」的约定（前端已实现，后端别把它破坏）

1. 取不到的数值一律 `null` → 界面显示「未接入」，不会补 0。
2. 演示补位（队列深度、空闲时的流转动画）必须显式开关，且带「演示」标记 + 斜纹环；关掉开关 → 显示「未接入」。
3. 处理速度 = 计数器差 ÷ 实际时间窗（`dt` 用真实轮询间隔，不写死 2s）。
4. `stage` 级读数（完成/迟到/阻塞/均耗时）在同 stage 的多个模式间共用，界面脚注已写明；若后端能给到 mode 级，请放进 `agent_metrics`（前端优先用 WS 的值覆盖轮询值）。
5. 拓扑来源徽章：`取自 /api/workflows/modes` 或 `本机镜像（接口不可用）`，两者不会混淆。

## 6. 托管与「独立 URL」怎么写（后端要做的第二件事）

- 构建：`cd web-ui && npm run build:bigscreen` → 产物 `web-ui/dist-bigscreen/`（`base` 已定为 `/bigscreen/`，asset 前缀 `/bigscreen/assets/…`，与 `/ui` 的产物互不覆盖）。
- 挂载建议（在 `/api`、`/healthz` 等之后、在 SPA `/ui` 之前都可以，但**不要复用 `/ui` 的挂载点**）：

  ```python
  BIGSCREEN_DIST = WEB_UI_DIST.parent / "dist-bigscreen"
  if BIGSCREEN_DIST.is_dir():
      app.mount("/bigscreen", StaticFiles(directory=str(BIGSCREEN_DIST), html=True), name="bigscreen")
  ```

- URL：`/bigscreen/`（`/bigscreen` 无斜杠 → 307，与 `/ui` 一致）。因为没有 router，`/bigscreen/任意子路径` 不必回落（现在也没人会请求）。
- **按要求不加进现有 web ui 层级**：侧栏不加条目，SPA 里不放跳转链接，大屏里也不放回 `/ui` 的链接；两边只在同一台后端上共用同源与同一批 `/api` 接口。
- 若正式挂载，`orchestrator/src/iqe_orchestrator/tools/hosting_smoke.py` 的深链清单应新增 `GET /bigscreen/ → 200` 与 `GET /bigscreen/assets/<带 hash 的文件> → 200`（本次未加：接口与挂载都还没落地，加了会让 `make ui-hosting` 红）。

## 7. 验收清单（后端做完后照此打勾）

1. `curl -s localhost:8080/api/bus/queues | jq '.items | length'` ≥ 15（12 条 agent 队列 + 3 条共享）。
2. broker 停掉时 `curl -i …/api/bus/queues` → `503`，且大屏徽章显示「未接入」而不是 0。
3. `websocat ws://localhost:8080/ws/bigscreen`，发 §2 的 subscribe 帧，1s 内看到 `snapshot`，2s 内看到 `agent_metrics`。
4. 注入一轮模拟流量（`POST /api/ops/inject`）后，大屏 `flow` 列表出现**带 case_id 的逐条**记录，且 `edge_id` 非空。
5. 前端视觉变化应为：WS 徽章从「轮询 2s（WS 未接入）」变成「WebSocket」；「等待量」仪表的「演示」标记消失、斜纹环变实环。若这两处没变，说明前端拿到的是空帧而不是真帧。
6. 等 §2/§3 真的存在了，再往 `api_contract_check.py` 加断言（**现在不能加**：断言不存在的接口会让 `make ui-check` 直接红）。

## 8. 已知限制与后续

- 3D 是自写投影（`engine3d.ts`，无 three.js/postprocessing）：辉光用径向渐变模拟，没有真 bloom；12 节点规模下 60fps 有余量，节点数上千才需要考虑换库或实例化绘制。
- 边的「点亮」与粒子来自轮询增量，粒度是 2s 窗口；WS 落地后才是逐条。
- `dlq_total` 是累计值，只有增量才进流转列表，避免把历史死信反复刷成新事件。
- 大屏无鉴权：只在内网/演示机上开；要出内网需要 token 或反代白名单（§2 首段已留位置）。
- 演示补位默认开着（便于演示），正式接上 §3 后建议把默认值改成关。
