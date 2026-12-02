# Agent 接入验证：完整命令 + 真实输出（L2 为主 / L1 可选）

> 给「要自己手动复现一遍」的人。前提：容器 `ci-allinone`（镜像 plan-a9）已起，
> 12 个 agent 全在线（`docker exec ci-allinone` 里 8101–8112 端口 healthz 全 200），
> 编排层 `/readyz` 返回 `ready`。
>
> **读者定位**：agent 接入方（业务方）把自己 agent 接进来，**只需做 L2**；
> 可选项 L1（照模板给自己 handler 写离线单测）。全链路回归（平台/编排维护方做）不在本文范围。
>
> 两层含义：
> - **L1**（可选模板）你的 handler 单测——离线、秒级、不碰 broker/PG，只证明「我的代码 + 契约」对。
> - **L2**（核心）单 stage 直发——只测你那一个 agent，证明「收队列→处理→发结果→PG 落地→编排层收到」这条线对。

---

## L1 — handler 单测（离线秒级）

### 命令

```bash
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -v
```

### 输出

```
$ .venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -v
============================= test session starts ==============================
platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0
rootdir: /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator
configfile: pyproject.toml
plugins: langsmith-0.16.3, anyio-4.16.0
collected 2 items

agents/tests/test_l1_my_handler.py ..                                    [100%]

============================== 2 passed in 0.08s ===============================
```

判定：**2 passed** 即过。它校验了两件事——
1. 你 `triage_handler(ctx)` 的 output 形状符合契约（`validate_stage_contract("triage","output")` + jsonschema）；
2. 缺 `case_id` 时会 `raise Blocked`（边界正确）。

> **Web UI 对应**：L1 本身没有 UI（离线单测）。但它在验证的「契约」可以在 `/ui/agents`（Agent 设置页）看到——
> 每个 stage.mode 一张卡，含 input/output 的 JSON schema。你改完 handler，去 `/ui/agents` 核对你那个模式
> （如 `triage.classify`）的 input/output 字段，确认两边一致。

---

## L2 — 单 stage 直发（只测你的 agent）

只发**一条** triage.classify 命令，绕过编排层 DAG，直接打你那个 agent 的收队列，
看它能不能收→处理→发结果→落 PG→被编排层收到。

### 底层代码链路：直发 → 消费 → 回发 是怎么发生的

> 以下全部引用当前代码（路径为仓库相对路径）。agent 侧 `agents/.../common/` 与编排层
> `orchestrator/.../common/` 是**字节相同的副本**（`tests/contract/test_common_parity.py` 按 sha256 拦），
> 所以 `agents/.../common/bus.py` 与 `orchestrator/.../common/bus.py` 内容一致，下引 agent 侧行号同样适用编排层。

#### 1) 直发：一条 JSON 怎么落到 `q.agent.<stage>.<mode>`

「直发」的两种来源生成**完全同构的 JSON**（都调 `make_command`）：

**来源 A —— 工具直发（L2 用的就是它）** `agents/src/iqe_agents/tools/mock_inject_triage.py`

```python
# :35-45 build_envelope —— 调同一个 make_command（run_id/step_id 带 mock 前缀）
payload.setdefault("mode", action)
env = envelope.make_command(stage=stage, action=action, payload=payload,
    run_id=f"mock{uuid.uuid4().hex[:8]}", step_id=f"m{action[:12]}",
    attempt=1, case_id=case_id, mode=action, scenario_hint=scenario)

# :54-55  连 broker（账号 ci_orch，和编排层同一个）
amqp_url = os.environ.get("AMQP_URL") or "amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci"

# :58-68  发出去
exch = await ch.declare_exchange("ci.cmd", aio_pika.ExchangeType.TOPIC, durable=True)
q = "q.agent." + rk.removeprefix("ci.cmd.")          # rk=ci.cmd.<stage>.<mode>
await ch.declare_queue(q, durable=True, passive=True)  # passive：只校验存在，不重建
msg = aio_pika.Message(body=envelope.dump(env), delivery_mode=2,
                       message_id=env["msg_id"], correlation_id=env["correlation_id"])
await exch.publish(msg, routing_key=rk)
```

envelope 形状（`common/envelope.py:95-124` `make_command` → `dump` :58-59 压成紧凑 JSON）：

```jsonc
{ "msg_type":"command", "produced_by":"orchestrator", "stage":"triage",
  "payload":{ "mode":"classify", "input":{ "case_id":"DEMO-…", … } },
  "idempotency_key":"DEMO-…:mclassify:1",   // = <case_id>:<step_id>:<attempt>  (envelope.py:123)
  "correlation_id":…, "case_id":"DEMO-…", "attempt":1, "ttl_ms":… }
```

**来源 B —— 编排层 dispatch（L3 真实链路）** `orchestrator/src/iqe_orchestrator/dispatch.py:102-161`

```python
# :120  payload 形状与工具完全一致
envelope_payload = {"mode": mode, "input": payload}
# :121  同一个 make_command（编排层 common 副本，字节一致）
env = make_command(stage=stage, action=action, case_id=case_id, run_id=run_id,
                   step_id=step_id, attempt=attempt, payload=envelope_payload, mode=mode, …)
# :138  写 PG stage_runs（status=dispatched）
await self.db.stage_run_open(key=env["idempotency_key"], …)
# :148-150  进程内 Future，按 idempotency_key 配对（单实例不变量的来源）
fut = asyncio.get_event_loop().create_future(); self.pending[key] = fut
# :153-161  发同一个 exchange / 同一路由键
await self.bus.publish(bus_mod.CMD_EXCHANGE, f"ci.cmd.{stage}.{action}", env,
    message_id=env["msg_id"], correlation_id=env["correlation_id"],
    headers={"idempotency_key": key, "case_id": case_id or "", "attempt": attempt}, priority=env["priority"])
```

**RabbitMQ 路由**（为什么直发能精确打到那个 agent 的队列）：
- `ci.cmd` 是 TOPIC exchange；12 个 agent 命令队列各绑**精确键** `ci.cmd.<stage>.<mode>`
  （`agents/common/bus.py:35-48` `AGENT_QUEUES` + `:174-176` `declare_topology`）。
  消息 rk = `ci.cmd.<stage>.<mode>` → 落到该 agent 独占队列，零竞争。
- agent 队列参数：`x-message-ttl=3600000` + 死信 `ci.dlx` / `ci.dlq.<stage>.<mode>`（`bus.py:136-146`）。
  投毒 / 超 TTL 的消息都进 `q.dlq`，只有编排层消费 DLQ（`dispatch.py:314-362`）。

#### 2) 消费：agent 收到一条消息做什么

agent 进程启动（`agents/src/iqe_agents/runtime.py:105-135` `run()`）：
`wait_ready` → `DB.create()` → `bus.connect(prefetch=1)`（:109-111，该队列在 `AGENT_QUEUES` 的 prefetch）→
`consume_agent(self.bus, mode_key, self._handle)`（:134）→ `bus.py:207-213` `queue.consume(handler, no_ack=False)`。

每条消息过 `_handle`（`runtime.py:145-303`，顺序固定）：

| # | 步骤 | 代码位置 |
|---|---|---|
| 1 | `load(body)` = JSON 解析 + `envelope.schema.json` jsonschema；不合法 → `nack_to_dlq`（不重投，进 DLQ） | :148-153 |
| 2 | 防御：非本进程 mode / `msg_type≠command` → `ack` 丢弃（不误伤他队列） | :160-166 |
| 3 | TTL 过期 → 回 `expired` 结果并 `ack`（不重跑） | :192-202 |
| 4 | 幂等层 2：`db.has_result(key)`（`stage_runs` 已有该 key 的 done）→ `dedup_skip layer=result`、`ack` | :205-209 |
| 5 | 幂等层 1：`db.claim(key, stage)` = `insert into msg_dedup on conflict do nothing`（`db.py:99-107`）→ 抢到=False → `dedup_skip layer=claim`、`ack` | :211-215 |
| 6 | 入参契约校验（`validate_stage_contract(stage,"input",mode)` + jsonschema）；违反 → `input_contract_violation` → DLQ | :219-232 |
| 7 | 建 `Ctx` + `ctx.sleep()`（mock jitter 150–500ms）+ `handler(ctx)`（真·阶段逻辑） | :234-238 |
| 8 | handler 内 `ctx.evidence()` → `db.save_evidence`（`db.py:117-138` `insert into evidence` → `db://evidence/<id>`）→ **PG evidence 落地就在这** | :60-70 |
| 9 | `make_result(status=ok/blocked/retryable)` → `bus.publish_result` → 走 `ci.result` rk `ci.result.<stage>.<mode>` 发回 `q.orch.<stage>.<mode>`（`bus.py:107-127`） | :291 |
| 10 | **先发结果再 `ack`**（design 02 §10：发布失败不 ack → broker redeliver → 幂等层吸收重复） | :292 |
| 11 | `result_published` 日志（演示里的 ③） | :293-303 |

#### 3) 回发：编排层怎么收到并配对

编排层启动时开 12 个结果消费者：`dispatch.py:77-85` → `consume_all_results`（`bus.py:216-224`，
每个 `q.orch.<stage>.<mode>` 一个消费者，互不竞争）+ `q.dlq` + `q.orch.events`。

每条结果过 `_handle_result`（`dispatch.py:265-312`）：

```python
# :267-273  解析 + 计数（/metrics 的 ci_results_inbound_total{stage,status}）
env = load(message.body); key = env["idempotency_key"]; status = env["payload"]["status"]
counters.inc("ci_results_inbound_total", stage=env["stage"], status=status)
# :274-294  result_consumed 日志（演示里的 ④）+ io_result_in
# :295-312  按 key 找进程内 Future
fut = self.pending.get(key)
if fut is None:            # ← L2 直发落这里（没建 case，没有在飞 pending）
    await self.db.stage_run_mark_late(key, status, …)   # 只把 dispatched/timeout/failed 改 late
    log warn "result_without_pending"                    # 预期告警，不是错误
    return
if not fut.done():
    fut.set_result(env)   # ← L3 全链路落这里：dispatch() 的 wait_for(fut) 解除阻塞，状态机推进
```

无论如何**必 `ack`**（`_on_result` :256-263，prefetch 有限，不 ack 会卡住整条队列的后续投递）。

#### 4) 一句话：「直发」到底模拟了哪一段

L2 直发**只替换了「编排层决定下一个 stage + 发命令」这一段**（来源 B 的 :138-161），换成工具（来源 A）；
agent 的消费段（第 2 节）与编排层的接收段（第 3 节）都是**真实在跑的代码**，不是模拟数据。
两处可观察差异：① 工具的 `run_id`/`step_id` 带 `mock`/`m` 前缀（值不同，结构相同）；
② 编排层多出一条 `result_without_pending`（因为没有在飞的 case 可推进，属 L2 预期行为）。

### 命令 + 输出（顺序执行）

```bash
# ① 直发 1 条 triage.classify 到 q.agent.triage.classify
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
```

```
$ sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
sent #1/1  case_id=DEMO-aef63c8d  routing_key=ci.cmd.triage.classify

共发 1 条 → q.agent.triage.classify
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged
```

```bash
# ② 立刻看队列被在线 agent drain（每个 q.agent 都有 1 个 consumer，ready/unacked 全 0）
sleep 1
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues name messages messages_unacknowledged consumers | grep -E 'q\.agent|q\.orch'
```

```
$ ... list_queues ... | grep -E 'q.agent|q.orch'
q.agent.triage.classify    0    0    1      # ← 你的 agent 在线，1 个 consumer，已 drain
q.orch.triage.classify     0    0    1      # ← 编排层在等 triage.classify 的结果，1 个 consumer
（其余 24 条 q.agent/q.orch 同理，全 0 0 1）
```

> 说明：`messages=0` 不是「没发」，是发出去后 **prefetch=1 的在线 agent 立刻取走处理**了（mock 150–500ms）。
> `consumers=1` 才是「你的 agent 真的连着这条队列」的铁证。

```bash
# ③ PG evidence 落地（你那条 triage 命令产出的证据）
sudo docker exec -e PGPASSWORD=ci-demo-pass ci-allinone \
  psql -h 127.0.0.1 -U postgres ci_triage \
  -c "select stage, count(*) from evidence where case_id='DEMO-aef63c8d' group by stage order by stage;"
```

```
$ ...
 stage | count 
--------+-------
 triage |     3     # ← 3 条 evidence（triage_note / skill_card / distilled_log）落库
(1 row)
```

```bash
# ④ 编排层日志确认收到该 stage 的结果（result_consumed，含 stage/case_id/age_ms）
sudo docker exec ci-allinone grep "result_consumed" /var/log/ci-triage/orchestrator.log | grep DEMO-aef63c8d | tail -1
```

```
$ ...
{"ts":"2026-12-02T01:54:06.906Z","level":"INFO","svc":"orchestrator","event":"result_consumed","stage":"triage","case_id":"DEMO-aef63c8d","key":"DEMO-aef63c8d:mclassify:1","status":"ok","age_ms":15,"redelivered":false}
```

判定：② consumer=1 + ③ evidence 3 行 + ④ `result_consumed stage=triage status=ok`，三层都对 = L2 过。

### 全部 12 个 agent：逐个触发 + 演示

上面用 triage.classify 走通了「收→处理→发结果→落 PG→被编排层收」。12 个 agent（8 阶段 × 12 mode）
每个有**独立收队列 `q.agent.<stage>.<mode>` + 独立账号**，`mock-inject-triage` 用
`--stage <stage> --action <mode>` 就能打到任意一个。逐个触发：

| # | agent（stage.mode） | 触发命令 | 演示结果（实测） |
|---|---|---|---|
| 1 | monitor.scan | `mock-inject-triage --stage monitor --action scan` | `result_published status=ok`（巡检，case_id=null） |
| 2 | triage.classify | `mock-inject-triage --stage triage --action classify` | ok，evidence 3 行 |
| 3 | reviewer.gate1 | `mock-inject-triage --stage reviewer --action gate1` | ok |
| 4 | reviewer.gate2 | `mock-inject-triage --stage reviewer --action gate2` | ok |
| 5 | reviewer.gate3 | `mock-inject-triage --stage reviewer --action gate3` | ok |
| 6 | remediation.fix | `mock-inject-triage --stage remediation --action fix` | ok（默认 payload 够用） |
| 7 | reproduction.evidence | `mock-inject-triage --stage reproduction --action evidence` | ok |
| 8 | reproduction.verify | `mock-inject-triage --stage reproduction --action verify` | ok |
| 9 | regression.check | `mock-inject-triage --stage regression --action check` | ok |
| 10 | regression.bisect | `mock-inject-triage --stage regression --action bisect` | ok |
| 11 | ticketing.create | `mock-inject-triage --stage ticketing --action create` | ok（默认 payload 够用） |
| 12 | reporting.case | `mock-inject-triage --stage reporting --action case --case-id <已存在的 case>` | ok；**case_id 不存在/无数据 → `blocked`（合法契约行为，不是故障）** |

> `reporting.case` 是唯一需要补 `--case-id` 的：它的 handler 要查 PG 里那个 case 的数据才能出报告，
> 查不到（case_id=None 或不存在）就 `blocked`。传一个真实存在的 case_id 即 `ok`。

一键验证脚本（发 12 条 + 查 12 个 agent 日志）：

```bash
# 取一个真实 case_id 给 reporting 用
REAL=$(sudo docker exec -e PGPASSWORD=ci-demo-pass ci-allinone \
  psql -h 127.0.0.1 -U postgres ci_triage -t -A -c "select case_id from cases order by case_id desc limit 1;")

declare -a P=(
  "monitor scan" "triage classify" "reviewer gate1" "reviewer gate2" "reviewer gate3"
  "remediation fix" "reproduction evidence" "reproduction verify"
  "regression check" "regression bisect" "ticketing create" "reporting case"
)
for pair in "${P[@]}"; do
  set -- $pair; s=$1; a=$2
  if [ "$s" = reporting ]; then
    sudo docker exec ci-allinone mock-inject-triage -n 1 --stage "$s" --action "$a" --case-id "$REAL"
  else
    sudo docker exec ci-allinone mock-inject-triage -n 1 --stage "$s" --action "$a"
  fi
done

# 查每个 agent 日志最近一条 result_published（12 个应全部 status=ok）
sudo docker exec ci-allinone sh -c \
  'for f in /var/log/ci-triage/agent-*.log; do grep -h "result_published" "$f" | tail -1 | grep -oE "\"svc\": \"[^\"]*\"|\"status\": \"[a-z]+\"" | tr "\n" " "; echo; done'
```

```
$ ...（预期输出，12 行，agent-svc + 对应 status，全 ok）
"svc": "agent-monitor-scan"    "status": "ok"
"svc": "agent-triage-classify" "status": "ok"
"svc": "agent-reviewer-gate1"  "status": "ok"
"svc": "agent-reviewer-gate2"  "status": "ok"
"svc": "agent-reviewer-gate3"  "status": "ok"
"svc": "agent-remediation-fix" "status": "ok"
"svc": "agent-reproduction-evidence" "status": "ok"
"svc": "agent-reproduction-verify"    "status": "ok"
"svc": "agent-regression-check"  "status": "ok"
"svc": "agent-regression-bisect" "status": "ok"
"svc": "agent-ticketing-create"  "status": "ok"
"svc": "agent-reporting-case"    "status": "ok"
```

判定：12 个 agent 各自日志都出现 `result_published` 且 `status=ok` = 12 个 agent 全都能被触发并回结果。

### 幂等：为什么「再执行一次」PG 不递增

这是**设计如此，不是 bug**。

- `mock-inject-triage` 构造 `idempotency_key = <case_id>:<step_id>:<attempt>`（`step_id=m<mode 前 12 位>`、`attempt=1`，`common/envelope.py:123`）。**固定 `--case-id` 时这个 key 是确定的**。
- agent 收到先过幂等层 1：`db.claim(key)` = `insert into msg_dedup on conflict (dedup_key) do nothing`（`agents/common/db.py:99-107`）。
- 同一 key 第二次 `claim()` 命中已存在记录 → 返回 False → agent 记 `dedup_skip`（layer=claim，`runtime.py:211-213`）并**跳过整个 handler，不再写 evidence**。
- `save_evidence` 本身是纯 INSERT 本应追加（`db.py:129`），但被 dedup 拦在门外。

**实测**：`--case-id DEMO-RESUME-TEST` 连发两次，`evidence` 恒 3 行不变；`msg_dedup` 里 `DEMO-RESUME-TEST:mclassify:1` 只有 1 行；`agent-triage-classify.log` 有 `dedup_skip layer=claim`。

这与真实 CI 语义一致：**同一逻辑命令重发，不应再产 evidence / 再建单**，否则会重复刷单。

**想要看到「递增」**：别固定 case_id（缺省每次生成随机 `DEMO-xxxx`），每次直发都是新 case，evidence 按 3 行/次累加（见 §L1 或下面的 L2 缺省直发）。

> **Web UI 对应**：
> - 队列级实时（哪个 agent 在线 / 积压多少）→ RabbitMQ 管理台 `http://<host>:15672`（账号 `ci_integration`，口令见 `deploy/secrets.env` 的 `CI_APP_PASS`），或 `rabbitmqctl`。
> - 编排层「收到结果」的计数 → `/ui/ops`（运行状态页）的 counters / stats：`ci_results_inbound_total{stage="triage"}` 每次收到会 +1。
> - `/ui/agents` 看契约，不直接看这条 L2 的实时数据（L2 是绕过 case 的直发，不进 `/ui/tasks` 台账）。

> **为什么不是一个 case 动 12 个 agent**：`gate1` 把 DAG 分两条路，**单 case 只走一条**
> （外部分支 9 个 / 内部分支 7 个，并集去重 = 12 个全在线）。agent 接入方只需保证「我负责的那个
> stage.mode 在它所属分支里被正确触发」；「12 个是否全覆盖」是平台侧全链路回归的事，不在本文。

---

## 一键复现清单

```bash
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator

# L1 离线单测
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -v

# L2 单 stage 直发（triage）
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues name messages consumers | grep triage.classify
sudo docker exec -e PGPASSWORD=ci-demo-pass ci-allinone psql -h 127.0.0.1 -U postgres ci_triage \
  -c "select stage,count(*) from evidence where case_id='$(sudo docker exec ci-allinone mock-inject-triage -n 0 --dry 2>/dev/null; echo)' group by stage;"   # case_id 从上面注入输出里抄
sudo docker exec ci-allinone grep result_consumed /var/log/ci-triage/orchestrator.log | tail -3
```

## 各层对应 Web UI 速查

| 层 | 看什么 | Web UI / 工具 |
|---|---|---|
| L1 | 你 handler 的 input/output 契约 | `/ui/agents`（契约卡） |
| L2 | 你的 agent 在线（consumer）、队列 drain、结果被收 | RabbitMQ 管理台 :15672 / `rabbitmqctl`；`/ui/ops` 的 counters |
