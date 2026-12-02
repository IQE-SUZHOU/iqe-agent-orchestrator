# Agent 接入指南（给业务同事）

> 你的目的：把「你负责的 stage.mode」从 mock 实现换成**你自己 agent 的实现**，
> 让编排层通过 RabbitMQ 把命令发给你、你处理完把结果发回编排层，case 状态机走完。
> 本文 ≤ 1 页核心 + 附录，照做即可。

## 0. 一句话架构

12 个独立 agent 进程（按 `stage.mode` 粒度），各独占 1 收队列 + 1 发队列 + 1 最小权限账号。
**替换 mock = 只改你的 `handler(ctx)`，队列/账号/routing key 全不动**。

```
编排层(ci_orch) --ci.cmd--> q.agent.<stage>.<mode> --你的 agent 消费--> 处理
        <----ci.result---- q.orch.<stage>.<mode> <---- 你 publish_result ---
```

## 1. 启动项目（本地 allinone 容器）

> **起容器/验活命令见 [onboarding.md §2](onboarding.md)**（build `deploy/build_allinone.sh` + `docker run` + `/readyz`）。
> 本文假设容器 `ci-allinone` 已起、`/readyz` 200。UI `http://127.0.0.1:18080/ui/`；RabbitMQ 管理台 `:15672`（`ci_integration / ci-demo-pass`，排障才要）。

## 2. 接入你的 agent

### 2.1 替换 mock（最常见：你负责某个 stage.mode，把它的处理逻辑换成你的）
**只改 1 个文件**：对应 stage 包下的 `playbook.py` 的 `handler(ctx)`。
- 收/发队列、账号、routing key、`AgentRuntime` 接线**都不用动**（已按你的 stage.mode 配好）。
- `handler(ctx)` 入参 `ctx`（含 `case_id`、`stage`、`mode`、`input`），返回 output dict（按你 stage 的契约）。

例：你负责 `triage.classify`，改 `agents/src/iqe_agents/triage/playbook.py` 的 `handler`，
把 mock 的 logdistiller/rca 判断换成你的真实逻辑。

### 2.2 从零写一个 agent（你负责一个全新 stage.mode）
最小骨架（容器内可直接跑，import 路径已验证）：

```python
# my_agent.py  —— 替换 mock 的 handler 版（推荐，只改 handler）
from iqe_agents.runtime import AgentRuntime, Ctx
from iqe_agents.triage import playbook   # 复用现有 playbook 的 handler 契约

def my_handler(ctx: Ctx) -> dict:
    # ctx.input 里有 case_id/job/signal/signature；按你 stage 的 input/output 契约处理
    return {
        "case_id": ctx.input.get("case_id"),
        "component": "gfx", "confidence": 0.9, "rca": "driver",
        "path": "external", "duplicate_of": None,
        "key_frames": ["crash@0x7f"], "kb_refs": ["gfx:crash"],
        "llm_calls": 0, "routed_reason": "my real logic", "os_stage": None,
    }

AgentRuntime("triage", my_handler, modes=["classify"]).run()   # 收 q.agent.triage.classify → 发 q.orch.triage.classify
```

```python
# my_agent_minimal.py  —— 裸骨架（从零，不依赖现有 playbook）
import asyncio, aio_pika
from iqe_agents.common import bus, envelope
from iqe_agents.common.envelope import make_result, dump
from iqe_agents.runtime import AgentRuntime, Ctx

async def handler(ctx: Ctx) -> dict:
    return {"case_id": ctx.input.get("case_id"), "ok": True}

AgentRuntime("triage", handler, modes=["classify"]).run()
```

> 运行：`runuser -u appuser -- env AMQP_URL=amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci \
>   SVC=agent-triage-classify HTTP_PORT=8102 /usr/local/bin/python my_agent.py`
> 账号 `ci_agent_<stage>_<mode>`（点转下划线），密码 `ci-demo-pass`（`CI_DEMO_PASS` 默认值）。

### 2.3 12 个 stage.mode 速查表（照表查你负责的行）

| stage.mode | 账号 | 收队列 | 发队列 | rk（结果） | 端口 |
|---|---|---|---|---|---|
| monitor.scan | ci_agent_monitor_scan | q.agent.monitor.scan | q.orch.monitor.scan | ci.result.monitor.scan | 8101 |
| triage.classify | ci_agent_triage_classify | q.agent.triage.classify | q.orch.triage.classify | ci.result.triage.classify | 8102 |
| reviewer.gate1 | ci_agent_reviewer_gate1 | q.agent.reviewer.gate1 | q.orch.reviewer.gate1 | ci.result.reviewer.gate1 | 8103 |
| reviewer.gate2 | ci_agent_reviewer_gate2 | q.agent.reviewer.gate2 | q.orch.reviewer.gate2 | ci.result.reviewer.gate2 | 8104 |
| reviewer.gate3 | ci_agent_reviewer_gate3 | q.agent.reviewer.gate3 | q.orch.reviewer.gate3 | ci.result.reviewer.gate3 | 8105 |
| remediation.fix | ci_agent_remediation_fix | q.agent.remediation.fix | q.orch.remediation.fix | ci.result.remediation.fix | 8106 |
| reproduction.verify | ci_agent_reproduction_verify | q.agent.reproduction.verify | q.orch.reproduction.verify | ci.result.reproduction.verify | 8107 |
| reproduction.evidence | ci_agent_reproduction_evidence | q.agent.reproduction.evidence | q.orch.reproduction.evidence | ci.result.reproduction.evidence | 8108 |
| regression.check | ci_agent_regression_check | q.agent.regression.check | q.orch.regression.check | ci.result.regression.check | 8109 |
| regression.bisect | ci_agent_regression_bisect | q.agent.regression.bisect | q.orch.regression.bisect | ci.result.regression.bisect | 8110 |
| ticketing.create | ci_agent_ticketing_create | q.agent.ticketing.create | q.orch.ticketing.create | ci.result.ticketing.create | 8111 |
| reporting.case | ci_agent_reporting_case | q.agent.reporting.case | q.orch.reporting.case | ci.result.reporting.case | 8112 |

> 账号/密码/队列在容器内 PG `users`/`rabbitmq` 已建好（`setup_broker.py`）；密码默认 `ci-demo-pass`。
> 最小权限：你的账号只能 read+consume 自己的 `q.agent.<stage>.<mode>`、write 自己的 `q.orch.<stage>.<mode>`。

> **逐个触发任意 agent**：`mock-inject-triage -n 1 --stage <stage> --action <mode>`（stage/action 取自上表 `stage.mode` 列，如 `--stage reviewer --action gate2`）。
> 全部 12 个的逐个触发 + 一键演示脚本与预期输出，见 [agent-验证实操.md](agent-验证实操.md) §4（`l2_direct_send_demo.py` 生成）。
> 特例 `reporting.case`：handler 要查 PG 里该 case 的数据，需补 `--case-id <已存在的 case>`，否则 `blocked`（合法契约行为）。

## 3. 验证（L2 为主 / L1 可选）

> 读者定位：**业务方把自己 agent 接进来，要验证的是「我那个 stage.mode 接对没」= L2**。
> **L2 单 stage 直发 4 步命令 + 全 12 逐个 + 幂等说明 + 代码级 mock agent（triage 参考）+ /ui/ops 计数器读法，全在 [agent-验证实操.md](agent-验证实操.md)。**
> L1 是你自己 handler 的离线单测（可选，模板 `agents/tests/test_l1_my_handler.py`，照抄换 stage/mode）。

## 4. 给同事 4 条命令（最小动作清单，L2 口径）

> 完整可复制版（含 PG evidence 查询 + Web UI 可观测）见 [agent-验证实操.md](agent-验证实操.md) §8 一键复现清单。最简 4 条：

```bash
# 1. 进容器
sudo docker exec -it ci-allinone sh
# 2. 直发 1 条到你 stage（换成你的 stage.mode）
mock-inject-triage -n 1 --stage triage --action classify
# 3. 看你 stage 队列 consumers=1（agent 在线）
rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged consumers | grep '<stage>.<mode>'
# 4. 编排层日志确认收到（status=ok）
grep 'result_consumed' /var/log/ci-triage/orchestrator.log | grep triage | tail -1
```

## 5. 踩坑（极简版）

| 坑 | 说明 |
|---|---|
| 改完 env 不生效 | `cfg` import 时定型，改 env 要**重启进程**；契约 JSON 有 mtime 热载不用重启 |
| `limit=-1` 报 500 | `limit` 不校验，前端夹范围（0→空数组，abc→422） |
| `/api/cases/{id}/stages` 不存在 | 端点是 `/trace`（stage_runs 时间线），不是 `/stages` |
| q.agent/q.orch 常态 0 | agent+编排层在线即时 drain（prefetch=1，150-500ms），管理台 15s 刷新拍不到 in-flight；要「非 0」看 `messages_unacknowledged`（agent 处理中） |
| 不能停 agent 造堆积 | allinone `entrypoint.sh` 用 `wait -n`，任一 agent 退出容器即停；演示用 in-flight 观察，别 TERM/STOP agent |
| 替换 mock 别动队列/账号 | 队列/账号/rk 已按你的 stage.mode 配好，只改 `handler(ctx)` 的逻辑 |
| 账号密码默认 ci-demo-pass | `CI_DEMO_PASS` 默认值；生产要改并轮换 |

## 附录：真实 case vs demo 直发

- **真实 case**（`/api/scan` 触发，平台侧全链路回归）：进 `cases` 表 + `stage_runs` 全 12-mode 链，`/ui/tasks` 看得到。
- **demo 直发**（`mock-inject-triage` / `demo-pipeline` 直发 q.agent，即 §3.1 的 L2）：只写 `evidence` 表，**不进** `cases`/`stage_runs` 状态机（编排层不订阅命令队列），`/ui/tasks` 看不到。
- **业务方验证接入用 L2（§3.1 直发）**。
