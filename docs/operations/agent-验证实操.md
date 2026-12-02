# Agent 验证实操（L1/L2 · 命令 + 真实输出 + 底层链路 + 12 逐个 + Web UI + RabbitMQ）

> 面向「要手动验证 agent 与编排层消息闭环」的人。前提：容器 `ci-allinone`（`local/iqe-allinone`）已起、`/readyz` 200、12/12 agent healthz 200（起容器 + 逐个验活命令见 `onboarding.md §2③④`）。
> 本文件合并了原 `three-stage-verification` / `使用与agent闭环实操` / `agent-单agent闭环验证实操` / `l2-逐个-agent-直发` 四篇内容。
> 约定：agent 侧真实消费/处理/回发是**真实在跑代码**；「直发」只模拟「编排层决定下一 stage + 发命令」那一段。

---

## 0. 三层定位（谁用哪层）

| 层 | 给谁 | 工具 | 测什么 |
|---|---|---|---|
| **L1 离线单测** | 写 agent 的人（改完 handler 秒级自证） | `pytest`（handler 单测，无 infra） | 你的 handler 输入输出对不对 |
| **L2 单 stage 直发** | agent 开发者（核心） | `mock-inject-triage` / `triage_agent_reference.py` | 你的 stage 收命令→处理→发结果 这条链路 + 幂等 |
| **L3 全链路** | 平台侧（业务方一般不跑） | `POST /api/scan` | 编排层驱动 12 agent 跑完一个 case 的 DAG |

---

## 1. L1 — handler 单测（离线秒级，无 infra）

给 agent 的 handler 写一个「构造合法 input → 调 handler → 断言 output 过契约」的单测，改完 handler 秒级验证（不连 MQ/PG）。

```bash
# 宿主机（仓库 .venv）
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -v
# 期望：2 passed（正常 + 缺必填抛 Blocked）

# 容器内（pytest 已打进 allinone 镜像；测试文件需先拷入，agents/tests 不在 site-packages）
sudo docker cp agents/tests/test_l1_my_handler.py ci-allinone:/tmp/
sudo docker exec ci-allinone python -m pytest /tmp/test_l1_my_handler.py -v
# 期望：2 passed, 1 warning（warning 是 PytestUnknownMarkWarning——容器里没注册 pytest.mark.unit，正常可忽略）
```

要点：`Ctx(stage=..., env=..., db=MagicMock(), fixtures=Fixtures(...))` + `patch ctx.evidence`（不真落 PG）；`validate_stage_contract(stage,"output",mode)` 套 output 校验。

---

## 2. L2 — 单 stage 直发（只测你的 agent）

对**一个** agent（如 `triage.classify`），四步验证「收命令 → 处理 → 发结果 → 编排层接收」：

```bash
# ① 触发：模拟编排层下发一条命令到 q.agent.triage.classify（纯发不收）
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify

# ② 队列（agent 在线即时 drain；裸 rabbitmqctl 列全量 ~28 队列，per-agent 用 grep 取 2 行）
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues -q \
  name messages_ready messages_unacknowledged consumers 2>/dev/null | grep -E "q\.(agent|orch)\.triage\.classify"

# ③ agent 日志：确认本 agent 收到 + 处理 + 发了结果（tail -1 = 刚发的这条，跨次可复制）
sudo docker exec ci-allinone sh -c \
  "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"

# ④ 编排层日志：确认结果被编排层消费（L2 直发无在飞 case → 同一 key 会出 result_consumed + result_without_pending 两行，后者 WARNING 属预期）
sudo docker exec ci-allinone sh -c \
  "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a triage | tail -1"
```

判定：① 发出命令（`case_id=DEMO-xxxx` 随机）；② 收/发队列 agent 在线=drain（`messages_ready/unacked≈0`，in-flight 短暂非 0）；③ agent 日志 `result_published status=ok`；④ 编排层日志出现 `result_consumed`（INFO）。

> **小白注意**：L2 直发（没有"在飞"的 case）时，同一个 key 会在编排层日志**同时出两行**——
> `result_consumed`（INFO）+ `result_without_pending`（WARNING）。
> WARNING 只表示"结果到了但没有在飞 case 等着它"，是 L2 直发的预期现象，**不是错误**。

> **每次测试都是新的**：`mock-inject-triage` 缺省随机 `case_id`（DEMO-*）；要复用真实 case 就 `--case-id <已存在的>`。L3 `/api/scan` 每次 `new_case` 全链路新 ULID。

---

## 3. 底层代码链路：直发 → 消费 → 回发（agent 侧真实代码怎么跑）

### 3.1 直发（工具 vs 编排层同构）
`mock_inject_triage.send_one`（`agents/src/iqe_agents/tools/mock_inject_triage.py:35-71`）构造 `make_command(stage, action, payload)` → 发 `ci.cmd` 交换 + 精确路由键 `ci.cmd.<stage>.<mode>` → 落到 `q.agent.<stage>.<mode>`。编排层 `dispatch.py:102-161` 走**同一套** `make_command` + `bus.publish`，JSON 逐字段一致（仅 `run_id`/`step_id` 带 `mock` 前缀 + 多一条 `result_without_pending`）。

### 3.2 消费（agent 收包 + 幂等两层 + 处理 + 回发，`agents/runtime.py:145-303` 11 步）
| 步 | 做什么 | 行 |
|---|---|---|
| 收 | `bus.consume_agent(self._handle)` 订阅 `q.agent.<stage>.<mode>`（prefetch=1） | :105-135 |
| 校验 | `load(body)` 失败 → `nack_to_dlq` | :148-153 |
| mode 防御 | 非本 agent 的 stage/mode → `ack` 丢弃 | :160-166 |
| 幂等层 2 | `db.has_result(key)`（`stage_runs` 已有 done）→ `dedup_skip layer=result` + `ack` | :205-209 |
| 幂等层 1 | `db.claim(key, stage)`（`msg_dedup on conflict do nothing`）抢不到 → `dedup_skip layer=claim` + `ack` | :211-215 |
| 入参契约 | `jsonschema.validate(input, validate_stage_contract(stage,"input",mode))` 违反 → `nack_to_dlq` | :219-232 |
| 处理 | `Ctx + ctx.evidence(...)（落 PG evidence）+ handler(ctx)` | :234-238 |
| 回发 | `make_result` → **先发结果再 `ack`**（发布失败不 ack → broker redeliver → 幂等层吸收） | :291-292 |

### 3.3 回发（编排层收结果，`dispatch.py:265-312`）
`consume_all_results(self._handle_result)` 订阅 12 个 `q.orch.<stage>.<mode>`；`_handle_result` 读结果、`pending.get(key)`：**命中** → `fut.set_result`（L3 全链路推进）；**未命中** → `result_without_pending`（L2 直发，不建 case，预期）。

### 3.4 幂等（重复同 key 不重复落库）
`idempotency_key = <case_id>:<step_id>:<attempt>`（`envelope.py:123`）。同一 key 重发：层 2 `has_result` 或 层 1 `claim` 命中 → `dedup_skip`（`msg_dedup` 表），**不重复写 evidence**。想看 evidence 递增 → 别固定 case_id（缺省每次随机，每跑 +N 行）。

---

## 4. 全 12 个 agent 逐个触发（速查表 + 一键验证）

每个 agent 独立收队列 `q.agent.<stage>.<mode>` + 独立账号 `ci_agent_<stage>_<mode>`。逐个 L2 直发：

| # | agent | 触发参数 | 期望 |
|---|---|---|---|
| 1 | monitor.scan | `--stage monitor --action scan` | ok（巡检，case_id=null） |
| 2 | triage.classify | `--stage triage --action classify` | ok，evidence 3 行 |
| 3 | reviewer.gate1 | `--stage reviewer --action gate1` | ok |
| 4 | reviewer.gate2 | `--stage reviewer --action gate2` | ok |
| 5 | reviewer.gate3 | `--stage reviewer --action gate3` | ok |
| 6 | remediation.fix | `--stage remediation --action fix` | ok |
| 7 | reproduction.verify | `--stage reproduction --action verify` | ok |
| 8 | reproduction.evidence | `--stage reproduction --action evidence` | ok |
| 9 | regression.check | `--stage regression --action check` | ok |
| 10 | regression.bisect | `--stage regression --action bisect` | ok |
| 11 | ticketing.create | `--stage ticketing --action create` | ok |
| 12 | reporting.case | `--stage reporting --action case --case-id <已存在>` | ok；case_id 不存在/无数据 → `blocked`（合法契约行为） |

**一键 12 个（生成器，每次运行都新）**：
```bash
.venv/bin/python agents/src/iqe_agents/tools/l2_direct_send_demo.py --out /tmp/l2.md
# 逐 agent：mock-inject-triage 触发 → 队列 → agent result_published → 编排层 result_consumed
# reporting.case 自动用 PG 里最新真实 case（无数据则 blocked，属正常）
```

---

## 5. 代码级参考：一个 mock agent（以 triage 为例）怎么收/处理/发

`agents/src/iqe_agents/tools/triage_agent_reference.py` 是自包含参考骨架（自连 broker，不依赖包内模块），展示「预期的输入和输出」：

```python
# 5.1 队列 + 两个角色账号（最小权限，实测确认）
RECV_QUEUE, RECV_RK = "q.agent.triage.classify", "ci.cmd.triage.classify"   # 收命令
SEND_QUEUE, SEND_RK = "q.orch.triage.classify", "ci.result.triage.classify" # 发结果
ORCH_URL  = amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci               # 唯一能发命令
AGENT_URL = amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci  # 收 + 发结果

# 5.2 构造命令 / 结果（与编排层 make_command/make_result 同构；msg_id/run_id 是 26 位 ULID）
def command_envelope(stage, mode, input, case_id, run_id, attempt=1, ...): ...
def result_envelope(command, status, output, evidence_refs=None, ...): ...

# 5.3 agent 核心：收 → 处理 → 发 → ack（先发结果再 ack）
async def on_command(res_ex, msg):
    command = load(msg.body); input = command["payload"]["input"]
    output = process(input)                        # agent 内部逻辑（mock 规则，可换真实推理）
    res_ex.publish(dump(result_envelope(command, "ok", output, command.get("evidence_refs"))),
                   routing_key=SEND_RK)
    await msg.ack()

# 5.4 订阅 + prefetch=1（与真 triage agent 一致）
q = await agent_conn.channel().declare_queue(RECV_QUEUE, durable=True, passive=True)
await q.set_qos(prefetch_count=1)
await q.consume(on_command, no_ack=False)

# 5.5 触发「新」case（ci_orch 发 N 个 NEW-<ULID> 到 RECV_QUEUE；每次运行都新，不复现）
cmd_ex = await orch_conn.channel().declare_exchange("ci.cmd", aio_pika.ExchangeType.TOPIC, durable=True)
await cmd_ex.publish(dump(command_envelope("triage","classify",new_case_input(),case_id,run_id())), routing_key=RECV_RK)

# 5.6 校验：result_envelope 套 triage.classify output 契约（14 必填）+ envelope.schema.json，应通过
```

关键设计：**两个角色两个账号**（`ci_orch` 发 / `ci_agent_triage_classify` 收+发，各自最小权限）；**prefetch=1** 与真 triage agent 一致；**先发结果再 ack**（发布失败会 redeliver，幂等层吸收重复）；`new_case_id()` 每次 `NEW-<ULID>`（不复现）。

跑法（容器内直接，脚本已 build 进镜像 site-packages）：
```bash
sudo docker exec ci-allinone python3 -m iqe_agents.tools.triage_agent_reference --count 3   # 真连
sudo docker exec ci-allinone python3 -m iqe_agents.tools.triage_agent_reference --dry      # 离线
```

> 小白注意（`--count N` 真连）：参考 agent 与容器内置的 agent-triage-classify **共用同一条 `q.agent.triage.classify` 队列**，两个消费者竞争消费，所以输出里 `processed < N`（部分命令被内置 agent 拿走）属正常，不代表参考实现失败；`rabbitmqctl list_consumers` 看到该队列 consumers=2 即可印证。

---

## 6. Web UI 能观测什么（`/ui/ops` 计数器 + 恒等式 + 边界）

`GET /api/counters`（或 `/ui/ops` 计数器面板，或 `/metrics`）暴露 6 组，按「agent 与编排层之间的缝」读：

| 组 | 指标 | 含义（对 agent 开发者） |
|---|---|---|
| ① 命令下发 | `ci_dispatch_total{mode,stage}` / `ci_scans_total` | 全链路驱动到你 agent 的次数（**L2 直发不写它**） |
| ② 结果接收 | `ci_results_inbound_total{stage,status}` / `ci_late_or_duplicate_results_total{stage}` / `ci_cases_finished_total` | 编排层**收到并 ack 的你 agent 结果**（L2 直发也涨）；未对上→late/dup |
| ③ 异常 | `ci_dlq_total{stage}` | 你 agent 发的坏结果（不合规进 DLQ），涨=有坏消息 |
| ④ 契约 | `ci_contract_unpinned_total` | P4 节点世代未钉全（配置热替换） |
| ⑤ 时延 | `ci_dispatch_wait_seconds_{count,max,avg}` | 等回执时长 |
| ⑥ 完成 | `ci_cases_finished_total` | 全链路跑完的 case 数 |

**恒等式**：`inbound(stage) ≈ dispatch(全链路对上) + late_dup(直发/重投)`。例（长跑容器 triage.classify）：`inbound=74 ≈ dispatch 35 + late_dup 39`；跑 L2 脚本再 +N。
> 新容器 `dispatch=0` 时该指标行不发射（Prometheus 零指标），grep 只出 inbound+late_dup；示例数字来自长跑，非每次相同。

**边界（本文 ≠ 全链路）**：L2 单 agent 直发走 `result_without_pending`，**不建 case、不建 stage_run**（NEW-* case 数=0），所以 `/ui/tasks`、`/ui/reports`、`ci_cases_finished_total` 看不到本次 L2；要看 case 台账 / 各 stage 计数 / 日报全亮，走 **L3 `/api/scan`**（编排层驱动 12 agent 跑完整张 DAG）。

---

## 7. RabbitMQ 连接（端点 + 账号 + 管理台）

| 端点 | 值 |
|---|---|
| AMQP（127.0.0.1） | `amqp://<user>:ci-demo-pass@127.0.0.1:5672/ci`（vhost=`ci`） |
| 管理台 UI（15672） | `http://127.0.0.1:15672/`（容器需 `-p 15672:15672` 映射；宿主浏览器 `http://localhost:15672/#/queues`） |

| 账号 | 用途 | 密码 | 权限 |
|---|---|---|---|
| `ci_orch` | 编排层：发 `ci.cmd.*` 全段 + 收 `q.orch.*`/`q.dlq`/`q.audit` | `ci-demo-pass`（demo 里由 `CI_DEMO_PASS` 派生；生产侧 secret 叫 `CI_APP_PASS`） | policy 通配 + ci.result/ci.dlq/ci.audit 全段读写 |
| `ci_agent_<stage>_<mode>` ×12 | 各 agent：收自己 `q.agent.<stage>.<mode>` + 发 `ci.result.<stage>.<mode>` | `ci-demo-pass` | configure/write/read 仅自己 3 段 |
| `ci_integration` | 集成测试 + **RabbitMQ 管理台登录**（management tag） | `ci-demo-pass` | management，可看/管全拓扑 |

> `guest` 已被**禁用**（entrypoint 启动时做"随机口令 + 清空 / 和 ci 两个 vhost 权限 + 去掉 administrator tag"三件事弱化；账号仍在 `list_users` 里但不可用，不是删除）。**管理台 UI 用 `ci_integration` / `ci-demo-pass` 登录**。

---

## 8. 一键复现清单

```bash
# L1（改 handler 后秒级）
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -v
# L2（单 stage 闭环，triage 为例，每次新 case）
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a triage | tail -1"
# 全 12 个
.venv/bin/python agents/src/iqe_agents/tools/l2_direct_send_demo.py --out /tmp/l2.md
# 代码级 mock agent（收/处理/发 完整闭环）
sudo docker exec ci-allinone python3 -m iqe_agents.tools.triage_agent_reference --count 3
# L3（平台侧全链路）
curl -s -X POST http://127.0.0.1:18080/api/scan -H 'Content-Type: application/json' -d '{"scenario":"new_failure","cases":3}'
```
