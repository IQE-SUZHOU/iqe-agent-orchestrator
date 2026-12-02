# 使用与 agent 闭环实操（dev_red_yzh）

> 一份从「**用这个项目** → **触发一个 agent 的四步** → **代码层面做一个 mock agent** → **Web UI 观测 + RabbitMQ 连接**」的实操记录。
> 分支：`dev_red_yzh`。配套参考骨架 `agents/src/iqe_agents/tools/triage_agent_reference.py`；12 个逐个演示 `docs/operations/l2-逐个-agent-直发.md`；入门 `docs/operations/onboarding.md`。
> allinone 一体镜像 = 一个容器里 PG + RabbitMQ + 编排层 + 12 mock agent 全起。

---

## §1 如何使用这个项目（基于 dev_red_yzh）+ 构建 Docker 镜像

### 1.1 拉分支
```bash
git checkout dev_red_yzh
```

### 1.2 构建 allinone 镜像
- 脚本：`deploy/build_allinone.sh`（`docker build -f deploy/allinone/Dockerfile`；**构建后跑一次镜像自检 `ci-selfcheck`（145 断言，全过才放行，与生产 `build_image.sh` 同）**）。
- **演示（本地不推 Harbor）**：
  ```bash
  sudo -n env ALLINONE_REPO=local/iqe-allinone PUSH=0 TAG=demo bash deploy/build_allinone.sh
  # → 本地镜像 local/iqe-allinone:demo
  ```
- **推生产 Harbor（默认行为，慎用）**：`bash deploy/build_allinone.sh`（`REGISTRY=172.31.0.3:7777`、`REPO=…/iqe-agent-orchestrator-allinone`，默认 `TAG=日期-时间-git短sha`、`PUSH=1`）。`PUSH=0` + `ALLINONE_REPO=local/…` 是演示安全档（脚本有门禁：`REPO` 必须 `*-allinone`，否则会拒绝覆盖生产主镜像）。
- **权限前置**：`sudo -n` 要求**免密 sudo**（本机已配；需输密码的机器去掉 `-n`）；`docker build/run/exec` 需要 **root 或 docker group** 权限，否则 `docker.sock` permission denied。

> **镜像 tag 说明（重要）**：下文命令里的 tag 全文统一写 `demo`（**示例占位名**），容器名统一 `ci-allinone`。**你实际 build 出来的 tag 若不是 `demo`（比如你之前建的 `plan-b1`），把下面命令里所有 `demo` 替换成你的 tag 即可，命令逻辑不变。** 想完全照文档：§1.2 用 `TAG=demo` 重新 build 一次就有了 `local/iqe-allinone:demo`。

### 1.3 起容器
```bash
CID=ci-allinone
sudo docker run -d --name "$CID" \
  -p 18080:8080 -p 15672:15672 \
  -e CI_DEMO_PASS=ci-demo-pass \
  local/iqe-allinone:demo
```
- `-p 18080:8080`：编排层 HTTP + Web UI（浏览器 `http://localhost:18080/ui/`）。
- `-p 15672`：RabbitMQ 管理台（`http://localhost:15672`）。
- `-e CI_DEMO_PASS=ci-demo-pass`：演示口令（PG + RabbitMQ 账号共用，= `CI_APP_PASS`）。

### 1.4 就绪判定（起完先确认 12 agent 在线）
```bash
sudo docker exec "$CID" curl -sf http://localhost:8080/readyz     # {"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"...","degraded_config":false}
sudo docker exec "$CID" sh -c 'for p in $(seq 8101 8112); do
  echo -n "8$p:"; curl -s -o /dev/null -w "%{http_code} " http://127.0.0.1:$p/healthz; done; echo'  # 全 200
```

---

## §2 触发一个 agent 的过程（四步，以 mock-inject-triage 直发）

「四步」= 把一条命令送到某 agent、看它处理、把结果推回编排层、确认编排层收到：

| 步 | 干什么 | 命令 |
|---|---|---|
| ① 触发 | 发 command 到 `q.agent.<stage>.<mode>`（rk `ci.cmd.<stage>.<mode>`） | `sudo docker exec "$CID" mock-inject-triage -n 1 --stage <s> --action <a>`（triage 可省 `--stage/--action`） |
| ② 队列消费 | 确认 1 consumer、ready/unacked 已 drain | `sudo docker exec "$CID" rabbitmqctl -p ci list_queues name consumers messages_ready messages_unacknowledged \| grep -E "q\.(agent\|orch)\.<s>\.<a>"`（rabbitmqctl 用容器内 Erlang cookie，**不需要 PGPASSWORD**；PG 口令只给查库用） |
| ③ agent 回执 | agent 日志里 `result_published`（本 agent 发回结果） | `sudo docker exec "$CID" sh -c "grep -a result_published /var/log/ci-triage/agent-<s>-<a>.log | tail -1"` |
| ④ 编排层确认收 | 编排层日志 `result_consumed`（收到并消费） | `sudo docker exec "$CID" sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log \| tail -3"` |

**triage.classify 代入（`s=triage`、`a=classify`）——可直接复制的 4 条命令**（表格里的 `<s>/<a>` 是占位符、`\|` 是 markdown 转义，复制请用下面代码块）：
```bash
CID=ci-allinone
# ① 触发
sudo docker exec "$CID" mock-inject-triage -n 1 --stage triage --action classify
# ② 队列消费（rabbitmqctl 不需要 PGPASSWORD）
sudo docker exec "$CID" rabbitmqctl -p ci list_queues name consumers messages_ready messages_unacknowledged | grep -E "q\.(agent|orch)\.triage\.classify"
# ③ agent 回执
sudo docker exec "$CID" sh -c "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"
# ④ 编排层确认收
sudo docker exec "$CID" sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | tail -3"
```

- 12 个 agent 的 `--stage/--action` 组合见 `docs/operations/l2-逐个-agent-直发.md`（一键脚本 `python3 agents/src/iqe_agents/tools/l2_direct_send_demo.py --out docs/operations/l2-逐个-agent-直发.md` 重新生成）。
- 幂等：固定 `--case-id` 时同 idempotency_key 只处理一次（`dedup_skip`，PG evidence 不翻倍）；不固定则每次随机 `DEMO-*`。

---

## §3 代码层面：实现一个 mock agent，看到「收 → 处理 → 发」

参考骨架 `agents/src/iqe_agents/tools/triage_agent_reference.py`（已提交）——它**连真实 RabbitMQ**，把「agent 预期的输入（command 信封）」和「预期的输出（result 信封）」跑给你看，与编排层 `dispatch` 同构。

### 3.1 关键常量（队列 / 路由键 / 账号）
```python
RECV_QUEUE = "q.agent.triage.classify"   # 收：agent 从编排层拿命令
RECV_RK    = "ci.cmd.triage.classify"
SEND_QUEUE = "q.orch.triage.classify"    # 发：agent 推结果回编排层
SEND_RK    = "ci.result.triage.classify"
CMD_EXCHANGE, RESULT_EXCHANGE = "ci.cmd", "ci.result"
# 两个角色两个账号（最小权限）：
ORCH_URL  = "amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci"                 # 唯一能发 ci.cmd（触发新 case）
AGENT_URL = "amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci" # 收 q.agent + 发 ci.result（结果）
```

### 3.2 预期输入 / 输出（信封，与 `envelope.make_command` / `make_result` 同构）
```python
def command_envelope(case_id):  # agent 收到的「输入」（编排层下发的 command）
    return {"msg_id": ulid(), "msg_type": "command", "schema": "v1",
            "produced_at": now_iso(), "produced_by": "orchestrator",
            "correlation_id": case_id, "run_id": ulid(), "case_id": case_id,
            "stage": "triage", "scenario_hint": None,
            "payload": {"mode": "classify", "input": sample_input(case_id)},
            "step_id": "t1", "attempt": 1, "idempotency_key": f"{case_id}:t1:1",
            "ttl_ms": 300000, "priority": 5}

def result_envelope(cmd, output, status="ok"):  # agent 发回的「输出」
    return {"msg_id": ulid(), "msg_type": "result", "schema": "v1",
            "produced_at": now_iso(), "produced_by": "triage",
            "correlation_id": cmd.get("case_id"), "run_id": cmd.get("run_id"),
            "case_id": cmd.get("case_id"), "stage": "triage",
            "payload": {"stage": "triage", "attempt": cmd.get("attempt", 1),
                        "status": status, "duration_ms": 0, "output": output, "evidence_refs": []},
            "step_id": cmd.get("step_id"), "attempt": cmd.get("attempt", 1),
            "idempotency_key": cmd.get("idempotency_key")}
```

### 3.3 agent 的处理核心（input → output，mock 规则表，可换成真实推理）
```python
def process(input_: dict) -> dict:
    comp = input_.get("context", {}).get("component") or "unknown"
    rca  = {"ci-infra":"infrastructure","driver":"driver","test":"test","image-build":"environment"}.get(comp, "unknown")
    path = "internal" if comp in ("ci-infra","test","toolchain","apt-repo","install") else "external"
    return {"case_id": input_.get("case_id"), "component": comp, "rca": rca,
            "confidence": 0.95 if comp != "unknown" else 0.30, "path": path,
            "os_stage": "build", "routed_reason": f"按 component={comp} 路由到 {path}（mock 规则）",
            "evidence": [], "duplicate_of": None, "kb_refs": [], "key_frames": [],
            "skill_refs": [], "triage_notes": [f"mock 判别：component={comp} → rca={rca}, path={path}"],
            "llm_calls": 0}   # triage.classify 的完整 output 契约（14 必填字段）
```

### 3.4 收 → 处理 → 发 → ack（agent 侧真实消费，摘录真文件）
```python
async def on_command(msg):
    cmd = json.loads(msg.body.decode("utf-8"))           # ② 收：反序列化 command（agent 预期输入）
    case_id = cmd["case_id"]
    output  = process(cmd["payload"]["input"])            # ③ 处理：agent 内部（可换成真实推理/取证）
    res     = result_envelope(cmd, output)                # ④ 发：构造 result（agent 预期输出）
    await res_ex.publish(                                 # 推结果到 q.orch（结果面）
        aio_pika.Message(body=json.dumps(res, ensure_ascii=False).encode("utf-8"),
                        content_type="application/json",
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
        routing_key=SEND_RK)
    await msg.ack()                                       # ⑤ 先发结果再 ack（与 agents/runtime.py 一致）
```

### 3.5 触发 + 收（两个账号两连接，摘录真文件）
```python
agent_conn = await connect_robust(AGENT_URL)               # agent 账号：收 q.agent + 发 ci.result
ach = await agent_conn.channel()
await ach.set_qos(prefetch_count=1)                        # 与真实 agent 一致：一次只拿 1 条
res_ex = await ach.declare_exchange(RESULT_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
recv_q = await ach.declare_queue(RECV_QUEUE, durable=True, passive=True)
await recv_q.consume(on_command, no_ack=False)             # 订阅

orch_conn = await connect_robust(ORCH_URL)                 # ci_orch：发命令（触发新 case）
cmd_ex = await (await orch_conn.channel()).declare_exchange(CMD_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
for i in range(count):
    await cmd_ex.publish(                                  # 推 command 到 q.agent（编排层动作）
        aio_pika.Message(body=json.dumps(command_envelope(new_case_id()), ensure_ascii=False).encode("utf-8"),
                        content_type="application/json",
                        delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
        routing_key=RECV_RK)                               # 每次 NEW-* 新 case（不复现、不手动输入）
```

### 3.6 容器内跑 + 输出
脚本已随镜像 build 打进 site-packages，**直接 `python3 -m` 跑，无需 docker cp**：
```bash
sudo docker exec "$CID" python3 -m iqe_agents.tools.triage_agent_reference --count 3
# [触发新] ×3（NEW-* 新 case）/ [收] q.agent.triage.classify / [处理] / [发] q.orch.triage.classify status=ok
# 末尾打印 [Web UI]：/ui/ops ci_results_inbound_total{stage="triage",status="ok"} +N
```
> `processed < count` 属预期：在跑的 mock triage 与脚本同队列竞争（prefetch=1），抢走的部分结果仍落 `q.orch`。
> 只有宿主改了脚本**没重新 build** 时，才用 `sudo docker cp agents/src/iqe_agents/tools/triage_agent_reference.py "$CID":/tmp/tref.py` + `python3 /tmp/tref.py`（临时副本）。正常流程：改 → build → `python3 -m` 直接跑。

---

## §4 Web UI 观测 + RabbitMQ 连接（账号密码）

### 4.1 Web UI（`http://localhost:18080/ui/`）
| 页面 | 看什么 | 对应本文 |
|---|---|---|
| `/ui/ops` | **counters**（Prometheus 文本，`/metrics` 同值）+ DLQ + stats | 本文主观测面 |
| `/ui/agents` | 12 个 stage.mode 的 input/output 契约（静态/动态，参考形状） | §3 信封形状 |
| `/ui/tasks` `/ui/scans` `/ui/reports` | case 台账 / 扫描 / 日报（**L3 全链路才亮**） | §2 全链路 |

**counters 六组读法**（`/api/counters` 文本，`/api/stats.counters` 是 dict 版，都累计、容器重启清零）：
① `ci_dispatch_total{mode,stage}`/`ci_scans_total`（全链路驱动）② `ci_results_inbound_total`/`ci_late_or_duplicate_results_total`/`ci_cases_finished_total`（结果接收）③ `ci_dlq_total`（异常）④ `ci_contract_unpinned_total`（P4 世代）⑤ `ci_dispatch_wait_seconds_*`（时延）。

**恒等式**：`inbound ≈ dispatch(全链路对上) + late_dup(直发/重投)`。triage.classify 实例：`inbound=74 ≈ dispatch 35 + late_dup 39`；跑 §3 脚本再 +N。
> 注：**新容器里 `ci_dispatch_total` 为 0 时该指标行不发射**（Prometheus 不写 0 值），上面 §4.1 的 grep 可能只出 2 行（inbound + late_dup）；跑一次 L3 `/api/scan` 后 dispatch 行才出现。示例数字来自长跑环境，非固定值。
```bash
sudo docker exec "$CID" curl -s http://localhost:8080/api/counters | grep -aE '^ci_(dispatch_total\{mode="classify",stage="triage"\}|results_inbound_total\{stage="triage",status="ok"\}|late_or_duplicate_results_total\{stage="triage",status="ok"\})' | sed 's/^ *//'
```

> 单 agent 闭环（§2/§3）走 `result_without_pending`、**不建 case**，所以 `/ui/tasks`·`/ui/reports`·`ci_dispatch_total` 看不到它；要「12 agent 全跑完一个 case」走 **L3 `/api/scan`**（见 `docs/operations/l2-逐个-agent-直发.md` 的全链路部分）。

### 4.2 RabbitMQ 连接（端点 + 账号密码）
- **端点**：容器内 `amqp://<user>:<pass>@127.0.0.1:5672/ci`（vhost=`ci`）；宿主侧 `amqp://<user>:<pass>@127.0.0.1:5672/ci`（已映射 15672 管理台 / 或自行 `-p 5672:5672`）。
- **管理台**：`http://localhost:15672`，账号 `ci_integration`，口令 `ci-demo-pass`。

| 账号 | 口令 | 权限 | 用途 |
|---|---|---|---|
| `ci_orch` | `ci-demo-pass` | 写 `ci.cmd` + 收 `q.orch.*`/`q.dlq`/`q.audit` + 读 | 编排层；**唯一能触发新 case**（`command_envelope` 发命令） |
| `ci_agent_<stage>_<mode>` ×12 | `ci-demo-pass` | 只 `q.agent.<stage>.<mode>` 消费 + `ci.result` 发布 | 各 mock agent（如 `ci_agent_triage_classify`） |
| `ci_integration` | `ci-demo-pass` | 全部 | 管理台 + 集成测试 |

> 口令 = 容器 `-e CI_DEMO_PASS`（演示默认 `ci-demo-pass`，= `deploy/secrets.env` 的 `CI_APP_PASS`）。最小权限：agent 账号**不能**写 `ci.cmd`（触发新 case 只能 ci_orch）——这是设计，不是 bug。
> 另：管理台 `list_users` 还会看到一个**已废的 `guest`**（随机口令、无 tag 无权限，别用）；tag 说明：`ci_orch`=`policy`、`ci_integration`=`management`，12 个 agent 账号无 tag。

### 4.3 队列速查（triage.classify）
- 收：`q.agent.triage.classify`（绑 `ci.cmd` rk `ci.cmd.triage.classify`）
- 发：`q.orch.triage.classify`（绑 `ci.result` rk `ci.result.triage.classify`）
- 12 个全表见 `docs/operations/l2-逐个-agent-直发.md` §速查。
