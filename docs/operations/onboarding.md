# 团队入门 · IQE CI 分诊编排系统

> 给刚接触本项目的同事。读完你能：① 说清这是什么系统 ② 在本地把它跑起来 ③ 接入自己的 agent 并**按三层测试验证**它正确。
> 所有命令都已在 `local/iqe-allinone:demo` 容器实跑过（12/12 agent、`/api/scan` 3 case closed、`/trace` 200）。

---

## 1. 这是什么（30 秒）

**Mock 的 CI 失败分诊流水线**：Jenkins 巡检发现失败 → 定位根因 → 三闸门裁决 → 修复/取证 → 回归 → 建单 → 日报。
1 个**编排层**（LangGraph）驱动 **12 个 agent 进程**，全部走 RabbitMQ 广播，状态落 Postgres，Web UI 是独立 Vue SPA。

> ⚠️ **这是 Mock 演示系统**：agent 的"智能"来自夹具与剧本（`fixtures/`），不是真做 RCA。
> 价值在**编排与契约的正确性**，不在业务真实度。业务方后续替换的是 handler 里的剧本逻辑，不是架构。

**12 个 agent = `stage.mode` 粒度**（多 mode 的 stage 拆成独立进程）：

| # | agent（进程） | 收命令队列 | 发结果队列 | 最小权限账号 |
|---|---|---|---|---|
| 1 | monitor.scan | `q.agent.monitor.scan` | `q.orch.monitor.scan` | `ci_agent_monitor_scan` |
| 2 | triage.classify | `q.agent.triage.classify` | `q.orch.triage.classify` | `ci_agent_triage_classify` |
| 3 | reviewer.gate1 | `q.agent.reviewer.gate1` | `q.orch.reviewer.gate1` | `ci_agent_reviewer_gate1` |
| 4 | reviewer.gate2 | `q.agent.reviewer.gate2` | `q.orch.reviewer.gate2` | `ci_agent_reviewer_gate2` |
| 5 | reviewer.gate3 | `q.agent.reviewer.gate3` | `q.orch.reviewer.gate3` | `ci_agent_reviewer_gate3` |
| 6 | remediation.fix | `q.agent.remediation.fix` | `q.orch.remediation.fix` | `ci_agent_remediation_fix` |
| 7 | reproduction.verify | `q.agent.reproduction.verify` | `q.orch.reproduction.verify` | `ci_agent_reproduction_verify` |
| 8 | reproduction.evidence | `q.agent.reproduction.evidence` | `q.orch.reproduction.evidence` | `ci_agent_reproduction_evidence` |
| 9 | regression.check | `q.agent.regression.check` | `q.orch.regression.check` | `ci_agent_regression_check` |
| 10 | regression.bisect | `q.agent.regression.bisect` | `q.orch.regression.bisect` | `ci_agent_regression_bisect` |
| 11 | ticketing.create | `q.agent.ticketing.create` | `q.orch.ticketing.create` | `ci_agent_ticketing_create` |
| 12 | reporting.case | `q.agent.reporting.case` | `q.orch.reporting.case` | `ci_agent_reporting_case` |

> 日报（`reporting` 的 `kind=daily`）折叠进 **reporting.case** 通道（`input.kind=daily`），不是第 13 个 agent。

**RabbitMQ 凭据**（demo allinone，口令统一 = `CI_APP_PASS` = `ci-demo-pass`）：

| 用途 | 账号 | 口令 | 连接串 |
|---|---|---|---|
| 12 agent 收/发（各最小权限） | `ci_agent_<stage>_<mode>` | `ci-demo-pass` | `amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci` |
| 编排层 | `ci_orch` | `ci-demo-pass` | `amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci` |
| RabbitMQ 管理 UI（15672） | `ci_integration` | `ci-demo-pass` | http://127.0.0.1:15672 |

> 所有 13 个账号（12 agent + ci_orch）共用同一个口令 `CI_APP_PASS`（demo 里 = `ci-demo-pass`，与 PG 同口令）。
> vhost 统一 `ci`（URL 里不编码，直接 `/ci`）。`rabbitmqctl` 走容器内 `root`（免密）。

---

## 2. 跑起来（10 分钟）

```bash
cd LAIC/iqe-agent-orchestrator

# ① 构建 allinone 镜像（编排层 + 12 agent + PG + RabbitMQ 全塞一个镜像）
#    注意：是 build_allinone.sh（一体镜像），不是 build_image.sh（生产主镜像）
PUSH=0 ALLINONE_REPO=local/iqe-allinone TAG=demo bash deploy/build_allinone.sh
#    产物：local/iqe-allinone:demo（本地，不推 Harbor；tag 可自取，本文示例用 demo）

# ② 起容器（PG:5432 / RabbitMQ:5672+15672 / 编排层 8080→18080 / agent 8101-8112）
sudo docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 \
  local/iqe-allinone:demo

# ③ 等 ~20s 后验活
sudo docker exec ci-allinone curl -s http://127.0.0.1:8080/readyz | head -c 120; echo
#    期望：12 agent 全 ready（svc=agent-*-*, ready=true）
sudo docker exec ci-allinone curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/ui/
#    期望：200（Vue SPA 挂在 /ui/）

# ④ 触发一轮全链路（mock 剧本跑 3 个 case）
curl -s -X POST http://127.0.0.1:18080/api/scan \
  -H 'Content-Type: application/json' -d '{"scenario":"new_failure","cases":3}' | head -c 300; echo
#    期望：{"status":"done","cases_created":3,...}
```

**容器内可执行**：`demo-pipeline`（5 步链路演示）、`mock-inject-triage`（直发命令）、`ci-selfcheck`（145 断言）、`ci-db-migrate`、`ci-broker-setup`。

---

## 3. 接入你的 agent（3 行骨架）

替换 mock 只需改**你的 `handler(ctx)`**，队列/账号/routing key 一律不动。
完整 12 agent 对照与替换步骤见 [agent-接入指南.md](agent-接入指南.md)。最小骨架：

```python
from iqe_agents.runtime import AgentRuntime, Ctx

async def handler(ctx: Ctx) -> dict:
    # 读 ctx.env["payload"]["input"]（你的 stage 的入参），产出符合契约的 output
    ...

AgentRuntime("<stage>", handler, modes=["<mode>"]).run()
# 收 q.agent.<stage>.<mode>（账号 ci_agent_<stage>_<mode>）→ 处理 → 发 q.orch.<stage>.<mode>
```

---

## 4. 三层测试（改完 agent 必须过这三层）

> 三层递进：**L1 不连 infra（秒级）→ L2 单 stage 直发（12 agent 在跑）→ L3 全链路（交付前）**。
> 改一行 handler 不该拉 12 个 agent，所以**先 L1**；只有 L1 绿了才进 L2/L3。
> **本文只给三层判定口径；L1/L2 的详细命令 + 全 12 逐个 + 底层代码链路 + 代码级 mock agent（triage 参考）+ /ui/ops 计数器读法 + RabbitMQ 账号，全在 [agent-验证实操.md](agent-验证实操.md)。**

### L1 · handler 单测（无 MQ/PG，离线秒级）

纯函数：造一个 `Ctx`（含 input）→ 调 `handler(ctx)` → 断言 output 过你 stage 的**输出契约**。
样例已落在 `agents/tests/test_l1_my_handler.py`（以 `triage.classify` 为例，你的 stage 换 import 名 + stage/mode 即可）。

**两种跑法，效果等价**（L1 不连任何 infra，所以宿主机、容器都行）：

```bash
# 跑法 A：宿主机（开发期最快——改 handler 立即验证，不碰容器）
cd LAIC/iqe-agent-orchestrator
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -q
# 期望：2 passed（output 过契约 + 缺 case_id 抛 Blocked 边界）

# 跑法 B：容器内（全在容器里做，不依赖宿主机 .venv）
#   镜像已装 pytest（deploy/allinone/Dockerfile 第 47 行）；测试文件先拷进容器
sudo docker cp agents/tests/test_l1_my_handler.py ci-allinone:/tmp/
sudo docker exec ci-allinone sh -c 'cp /tmp/test_l1_my_handler.py /usr/local/lib/python3.12/site-packages/_l1test.py; cd /tmp && python -m pytest /tmp/test_l1_my_handler.py -q'
# 期望：2 passed
```

> **为什么默认跑法 A 是宿主机？** L1 的价值就是「不连 infra、秒级」——你改的是自己 handler（在仓库里），
> 宿主机 `.venv` 已装 pytest，改一行立即验证、不用拉容器。容器（跑法 B）是给「只有一台机器、想全程在容器里」的场景。
> 关键点：`Ctx(db=MagicMock(), fixtures=Fixtures(cfg.fixtures_dir))`，把 `ctx.evidence` patch 成 async no-op（不写 PG）。
> 用 `validate_stage_contract("<stage>","output")` + `jsonschema.validate` 卡 output。

### L2 · 单 stage 直发（12 agent 在跑，只测你的）

直发 1 条命令到你的 `q.agent.<stage>.<mode>`，看你 agent 消费 + 结果进 `q.orch` + PG 证据落地：

```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
# 输出：sent #1/1  case_id=DEMO-xxxx  routing_key=ci.cmd.triage.classify
#       共发 1 条 → q.agent.triage.classify

# 看队列被即时 drain（在线 agent prefetch=1）
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged \
  | grep -E 'q\.(agent|orch)\.triage\.classify'
# 期望：两队列 ready/unacked 都是 0（被消费完）

# 看 PG 证据落地（agent 处理写了 evidence）
sudo docker exec ci-allinone sh -c \
  "PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres -d ci_triage -t -A \
   -c \"select case_id,kind from evidence order by created_at desc limit 3;\""
# 期望：刚才的 case_id 有 triage_note / skill_card / distilled_log 等行

# 看编排层确实收到了 agent 的结果（关键判定）
sudo docker exec ci-allinone sh -c \
  'grep result_consumed /var/log/ci-triage/orchestrator.log | tail -2'
# 期望：{"event":"result_consumed","stage":"triage","case_id":"DEMO-...","status":"ok"}
```

> 编排层收结果的两条观察线（任一即可证"agent 发的确实到了编排层要收的队列"）：
> ① 日志 `/var/log/ci-triage/orchestrator.log` 的 `result_consumed`（逐条，含 stage/case_id/key/status/age_ms）
> ② `/metrics` 的 `ci_results_inbound_total{stage="<stage>.<mode>"}` 增量
> **全通判定 = 你的 stage 出了 1 条 `result_consumed`。**

### L3 · 全链路（交付前）

```bash
# 触发 3 case 全链路
curl -s -X POST http://127.0.0.1:18080/api/scan -H 'Content-Type: application/json' \
  -d '{"scenario":"new_failure","cases":3}'

# 等 ~4s 收口，看 cases 终态（PG）
sudo docker exec ci-allinone sh -c \
  "PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres -d ci_triage -t -A \
   -c \"select case_id,status from cases order by created_at desc limit 3;\""
# 期望：3 个 case 全 closed

# 看一个完整 8 阶段分支的 stage_runs（case_id 非空的里取阶段最多的）
sudo docker exec ci-allinone sh -c \
  "PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres -d ci_triage -t -A \
   -c \"select case_id,count(*) from stage_runs where status='done' and case_id is not null \
        group by case_id order by count(*) desc limit 1;\""
# 取那个 case 的 8 阶段
sudo docker exec ci-allinone sh -c \
  "PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres -d ci_triage -t -A -F' | ' \
   -c \"select stage,mode,status from stage_runs where case_id='<上一步的case_id>' order by stage,mode;\""
# 期望：triage.classify / reviewer.gate1 / reproduction.evidence / regression.check /
#       regression.bisect / reviewer.gate3 / ticketing.create / reporting.case 全 done

# /trace 端点 200
curl -s -o /dev/null -w "trace=%{http_code}\n" http://127.0.0.1:18080/api/cases/<case_id>/trace
```

### 判定口径

| 层 | 过了说明 | 没过怎么办 |
|---|---|---|
| L1 | handler 逻辑 + 契约对 | 改 handler，不连 infra 就能修 |
| L2 | 队列/账号/结果回传路径对 | 查账号权限、routing key、agent 是否在线（`rabbitmqctl list_consumers`） |
| L3 | 整条编排链路对 | 查编排层日志、闸门裁决、`/trace` 定位卡在哪一 stage |

---

## 5. 离线门禁（改代码必跑，不用容器）

```bash
make test          # 单测 + 契约（当前 218 passed）
make selfcheck     # 12 剧本 145 断言
make gen-check     # modes_detail 最新 + nodes.json 一致 + stamp 12 mode
make lint && make typecheck   # ruff 干净；mypy 不超存量（94）
```

---

## 6. 踩坑（别再发现一遍）

| 坑 | 事实 | 对策 |
|---|---|---|
| allinone 容器 `wait -n` | **任一 agent/orchestrator 子进程退出 → 容器立刻停**（fail-fast 设计） | 别 `kill` 单个 agent 来"造堆积"；堆积/in-flight 观察只能在 agent 在线时发命令看 unacked 闪现，不能 STOP/TERM 任一 agent |
| PG 直连账号 | `ci_orch` 角色 peer 认证失败，连不上 | 用 `psql -h 127.0.0.1 -U postgres` + `PGPASSWORD=ci-demo-pass`（与编排层同账号） |
| 编排层日志路径 | 真实在 `/var/log/ci-triage/orchestrator.log` | 别找 `/opt/iqe/logs`（不存在） |
| `stage_runs` 无 `created_at` | 该表排序列不是 created_at | 用 `group by case_id` 或 `order by stage,mode` |
| demo-pipeline/ci-selfcheck 命令不存在 | allinone 镜像**已内置**这两个 console script；若你的容器是早期 build（脚本加入前）没有 | `command -v demo-pipeline` 没有就 `deploy/build_allinone.sh` 重建镜像再起容器 |
| `/ui/agents` 页 | 是**契约设置页**（`GET /api/agents/contracts`，12 条），不是实时队列 | 实时队列看 RabbitMQ 管理台 15672（ci_integration/ci-demo-pass）或 `rabbitmqctl` |

---

## 7. 一句话总结

**这是编排演示系统：12 个 agent 按 `stage.mode` 独立部署，替换 mock 只改 `handler`，三层测试（L1 单测 → L2 单 stage 直发 → L3 全链路）验证你接入的 agent 正确。**
