# Event Bus 配置接口契约（已实现，页面已接真数据）

> **状态（2026-12-02 更新）：后端已实现并上线 dev 集群。** `bus_api.py` 提供
> `GET /api/bus/topology`（12 个 mode、命令/回程双队列实时态）、`GET /api/bus/queues[?prefix=]`、
> `GET /api/bus/queues/{queue}/peek`、`PUT /api/bus/agents/{key}`（key 可为 `stage.mode` 或裸 stage，
> 支持 `dry_run` / `recreate`，422 带 `contract_errors`）与 `GET /api/bus/changes`（改动台账）。
> 前端 `/ui/bus` 已重写为 **Agent 队列列表**（一行 = 一个 mode，每行两条队列可点）+
> **配置弹层**（BusQueueDialog）：数据全部来自上述接口，不再退回本机镜像——
> 本文早期版本描述的 `src/data/bus-topology.ts` 镜像与 `src/utils/busConfig.ts` 已删除。
> 下文是拆分前的契约设计稿，与实现有出入处以 `orchestrator/src/iqe_orchestrator/bus_api.py` 为准。

---

## 1. 先弄清「现有配置」在哪（接口要读写的就是这些）

| 内容 | 现在住在哪 | 可改吗 |
| --- | --- | --- |
| 每个 agent 的队列名、绑定键、prefetch | `orchestrator/src/iqe_orchestrator/common/bus.py` 的 `AGENT_QUEUES` 常量（`agents/` 侧同名副本） | 只能改代码 |
| 队列参数 `x-message-ttl` / `x-dead-letter-exchange` / `x-dead-letter-routing-key` | 同文件 `_queue_args()` | 只能改代码 |
| 交换机与共享队列绑定（`q.orch.*`、`q.audit.*`、`q.dlq`） | 同文件 `declare_topology()` | 只能改代码 |
| vhost、账号、账号权限矩阵 | `orchestrator/src/iqe_orchestrator/tools/setup_broker.py` | 跑脚本改 broker |
| 每个 stage 用哪个账号、HTTP 端口 | `scripts/run_local.sh`（K8s 侧在 `deploy/`） | 改部署 |
| 编排侧旋钮 `ORCH_PREFETCH=64`、信封 `TTL_MS=900000` | `common/config.py`（环境变量） | 改 env |

**这就是接口没实现前页面上显示的数字的来源**，前端镜像文件 `web-ui/src/data/bus-topology.ts` 逐字段抄自上面三处。
改仓库默认值时请同步这份文件，否则页面会显示旧值。

### 1.1 现有值（8 个 agent）

| stage | 队列 | 绑定键（绑到 `ci.cmd`） | prefetch | 账号 | 端口 |
| --- | --- | --- | --- | --- | --- |
| monitor | `q.agent.monitor` | `ci.cmd.monitor.#` | 1 | `ci_agent_monitor` | 8101 |
| triage | `q.agent.triage` | `ci.cmd.triage.#` | 4 | `ci_agent_triage` | 8102 |
| reviewer | `q.agent.reviewer` | `ci.cmd.reviewer.#` | 4 | `ci_agent_reviewer` | 8103 |
| remediation | `q.agent.remediation` | `ci.cmd.remediation.#` | 2 | `ci_agent_remediation` | 8104 |
| reproduction | `q.agent.reproduction` | `ci.cmd.reproduction.#` | 4 | `ci_agent_reproduction` | 8105 |
| regression | `q.agent.regression` | `ci.cmd.regression.#` | 2 | `ci_agent_regression` | 8106 |
| ticketing | `q.agent.ticketing` | `ci.cmd.ticketing.#` | 2 | `ci_agent_ticketing` | 8107 |
| reporting | `q.agent.reporting` | `ci.cmd.reporting.#` | 2 | `ci_agent_reporting` | 8108 |

命令的 routing key 是 `ci.cmd.<stage>.<mode 短名>`（`dispatch.py`），所以绑定键前缀必须是 `ci.cmd.<stage>.`。

共享队列（只有编排层有权限声明）：`q.orch.results`(`ci.result.*`)、`q.orch.events`(`ci.event.#`)、
`q.dlq`(`ci.dlq.#`)、`q.audit.results`(`ci.result.*`, TTL 7 天, 上限 50000)、`q.audit.events`(`ci.event.#`, TTL 30 天, 上限 50000)。

---

## 2. `GET /api/bus/topology` — P1（读现值）

**语义要求：返回 broker 里的现值，不是仓库常量。** 实现方式：用 RabbitMQ 管理 API
（`GET /api/queues/{vhost}`、`/api/exchanges/{vhost}`、`/api/bindings/{vhost}`）读出来再组装；
账号密码走现有 env，不要把口令回显进响应。

响应形状（前端已按此定义：`web-ui/src/api/types.ts` 的 `BusTopologyResponse`）：

```json
{
  "vhost": "ci",
  "exchanges": [
    {"name": "ci.cmd", "type": "topic", "writers": "只有编排层（账号 ci_orch）", "consumed_by": "q.agent.*（8 个）"}
  ],
  "agents": [
    {
      "stage": "monitor",
      "queue": "q.agent.monitor",
      "exchange": "ci.cmd",
      "binding_key": "ci.cmd.monitor.#",
      "prefetch": 1,
      "message_ttl_ms": 3600000,
      "dlq_exchange": "ci.dlx",
      "dlq_binding_key": "ci.dlq.monitor",
      "account": "ci_agent_monitor",
      "http_port": 8101,
      "modes": ["monitor.scan"]
    }
  ],
  "shared_queues": [
    {"name": "q.orch.results", "bound_to": "ci.result", "binding_key": "ci.result.*",
     "ttl_ms": 3600000, "max_length": null}
  ],
  "source": "rabbitmq-mgmt:实时"
}
```

错误约定：

- broker 不可达 → **503** + `{"detail": "broker 不可达: <原因>"}`。前端显示「读不到 broker」，
  不会显示成「没有配置」（这两件事必须能区分）。
- `prefetch` 属于 agent 进程的 `set_qos`，broker 侧读不到：请在响应里回该单元**当前生效的配置源**
  （读代码常量就回代码常量，读 `common/data/bus-queues.json` 就回那个文件），并在 `source` 里写清。

## 3. `PUT /api/bus/agents/{stage}` — P1（写配置）

请求体（`BusUpdateRequest`）：

```json
{
  "queue": "q.agent.monitor",
  "exchange": "ci.cmd",
  "binding_key": "ci.cmd.monitor.#",
  "prefetch": 2,
  "message_ttl_ms": 3600000,
  "dlq_exchange": "ci.dlx",
  "dlq_binding_key": "ci.dlq.monitor",
  "account": "ci_agent_monitor",
  "note": "monitor 单条扫描较慢，先把并发从 1 提到 2"
}
```

服务端行为（顺序不能换）：

1. **先校验，不落 broker**。以下规则违反就 422，`contract_errors` 里逐条给原因（前端本机也按同一套规则预校验，
   见 `web-ui/src/utils/busConfig.ts`，两边规则要一致）：
   - `queue` 必须等于 `q.agent.<stage>`：账号 configure 权限是 `^(q\.agent\.<stage>|ci\.result)$`，改了 agent 起不来。
   - `exchange` 必须是 `ci.cmd`；`binding_key` 必须以 `ci.cmd.<stage>.` 开头（不带 `#` 结尾时给告警：只收特定 mode）。
   - `prefetch` 整数 1..64；`message_ttl_ms` ≥ 1000。
   - `dlq_exchange` 必须已存在；`dlq_binding_key` 必须以 `ci.dlq.` 开头，否则死信进不了 `q.dlq`。
   - `account` 必须存在且属于该 stage（`ci_agent_<stage>`）。
2. **区分热改与必须重建**：`binding_key`（删旧绑定 + 加新绑定）、`prefetch` 属于运行期；
   `queue` / `message_ttl_ms` / `dlq_*` 属于队列声明参数——**RabbitMQ 队列参数不可变**，
   直接重新声明会 406 `PRECONDITION_FAILED`。默认**不自动删队列**（删队列会丢在途消息），
   只有请求带 `?recreate=true` 才做，且响应里必须给出会丢多少条（读 broker 的 `messages`）。
3. **让改动真的生效**：现在 `AGENT_QUEUES` 是代码常量，PUT 改完 agent 行为不会变。实现时请把它挪到数据文件
   （建议 `common/data/bus-queues.json`，`bus.py` 启动时读它，默认值与现常量保持一致，env `BUS_QUEUES_PATH` 可覆盖），
   否则这个接口只是写了个没人读的表——这是本契约最重要的一条。
4. **审计**：写一条 event（谁改了什么、旧值新值），并让「运行状态」页能查到。
5. 响应（`BusUpdateResult`）：

```json
{
  "stage": "monitor",
  "changed": ["prefetch"],
  "restart_required": true,
  "requires_queue_recreate": false,
  "broker_error": null
}
```

- 422：`{"detail": "配置不合法", "contract_errors": [{"path": "binding_key", "message": "前缀必须是 ci.cmd.monitor."}]}`
- 409：队列参数冲突（406 PRECONDITION_FAILED 的翻译），提示需要 `?recreate=true`
- 404：stage 不存在

## 4. 还想要但优先级靠后

- `GET /api/bus/queues`：每条队列的 `messages` / `consumers` / `messages_unacknowledged` / 绑定列表。
  有了它，「运行状态」页就能直接看出「某 agent 队列积压」而不是等 DLQ 表爆炸。
- `PUT …?dry_run=true`：只校验+返回将发生什么（含会不会重建队列），不动 broker。调试页与 CI 都好用。

## 5. 前端已经做到的（接口补齐前照这些活）

| 能力 | 实现位置 | 数据来源标注 |
| --- | --- | --- |
| 展示 8 个 agent 现有配置 | `src/pages/BusPage.vue` | 读接口 404 → 退回 `src/data/bus-topology.ts`，卡片上写明「来源：本机镜像（…）」 |
| 交换机 / 共享队列只读拓扑 | 同上（跨两列那张卡） | 同上 |
| 编辑 8 个字段 | 同上 | 改动存 `localStorage["iqe.bus.config.v1"]`，行上打「本机已改 N」 |
| 与现有配置的差 | `utils/busConfig.ts` 的 `diffAgainst` | 逐字段 `旧 → 新` |
| 本机校验（13 条规则）+ 跨 agent 冲突 | `utils/busConfig.ts` | 规则来自 `bus.py` 与 `setup_broker.py` 的真实约束 |
| 请求预览 + curl、生效条件说明 | `BusPage.vue` 折叠块 | 写清「绑定/prefetch 热改、队列参数要重建、账号要重跑 setup_broker」 |
| 下发 | `api/client.ts: busUpdate()` | 404 → 回执「接口未接入（404）」，不伪造成功 |

自检（本机跑过）：默认 8 个 agent 的现有配置 0 告警、无跨 agent 冲突；13 个故意写错的用例全部被拦住
（队列改名 / 绑定键前缀 / prefetch 0 → error；prefetch 24 / TTL 30 秒 / 死信路由换前缀 / 账号改名 → warn）。

## 6. 接口就绪后的验收

1. 给 `orchestrator/tools/api_contract_check.py` 加断言：非法 `binding_key` → 422 且带 `contract_errors`；
   合法 → 200 且 `requires_queue_recreate` 与实际改的字段一致；broker 不可达 → 503。
2. 页面冒烟：`/ui/bus` 读到的 prefetch 与 `bus.py` 一致；改 TTL 后回执出现「要先重建队列」。
3. 深链回落已覆盖：`make ui-hosting` 的深链清单已含 `/ui/debug`，补接口后请一并加 `/ui/bus`（前端侧已加）。
4. 若最终路径不叫 `/api/bus/*`，前端只需改 `src/api/client.ts` 里 `busTopology()` / `busUpdate()` 两处。
