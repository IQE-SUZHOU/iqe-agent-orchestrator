# 团队入门 · IQE CI 分诊编排系统

> 给刚接触本项目的同事。读完你能：① 说清这是什么系统 ② 在本地把它跑起来 ③ 接入自己的 agent 并**按三层测试验证**它正确。
> 本文所有命令都在 `local/iqe-allinone:demo` 容器实测过（12/12 agent healthz 200、`/api/scan` 3 case closed、`/trace` 200）。

---

## 1. 这是什么（30 秒）

**一条 mock 的 CI 失败分诊流水线**：Jenkins 巡检发现失败 → 定位根因 → 三闸门裁决 → 修复/取证 → 回归 → 建单 → 日报。
1 个**编排层**（LangGraph 状态机，负责"下一步走哪个阶段"）驱动 **12 个 agent 进程**，全部走 RabbitMQ（消息队列：agent 之间互不直连，靠发/收消息协作），状态落 Postgres（数据库），Web UI 是独立 Vue SPA。

> ⚠️ **这是 mock 演示系统**：agent 的"智能"来自夹具与剧本（`fixtures/`），不是真做 RCA（根因分析）。
> 价值在**编排与契约的正确性**，不在业务真实度。业务方后续替换的是 handler 里的剧本逻辑，不是架构。

**12 个 agent = `stage.mode` 粒度**（一个阶段有多种子任务 mode 的，拆成多个独立进程，每个进程只管一种）：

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

**RabbitMQ 凭据**（demo allinone，口令默认都是 `ci-demo-pass`，由容器环境变量 `CI_DEMO_PASS` 派生；k8s/生产侧对应 secret 叫 `CI_APP_PASS`，demo 里不用管）：

| 用途 | 账号 | 口令 | 连接串 |
|---|---|---|---|
| 12 agent 收/发（各最小权限） | `ci_agent_<stage>_<mode>` | `ci-demo-pass` | `amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci` |
| 编排层 | `ci_orch` | `ci-demo-pass` | `amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci` |
| RabbitMQ 管理 UI（15672） | `ci_integration` | `ci-demo-pass` | http://127.0.0.1:15672 |

> 全部 13 个账号（12 agent + ci_orch）共用一个口令（demo 默认 `ci-demo-pass`，与 PG 同口令）。
> vhost 统一 `ci`（URL 里不编码，直接 `/ci`）。`rabbitmqctl` 走容器内 `root`（免密）。
> 小白注意：`ci_orch` 只是 **RabbitMQ 账号**，不是数据库角色——Postgres 里没有任何 `ci_*` 角色，连 PG 一律用 `postgres`（见 §6 踩坑表）。

---

## 2. 跑起来（10 分钟）

> **前置**：本机的 docker 需要 `sudo`（普通用户对 docker.sock 没有权限）。下面每条 docker 命令都带了 `sudo`，照抄即可。

```bash
# 先进入仓库根目录（路径是示例，换成你自己的 clone 位置）
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator

# ① 构建 allinone 镜像（编排层 + 12 agent + PG + RabbitMQ 全塞一个镜像）
#    注意：是 build_allinone.sh（一体镜像），不是 build_image.sh（生产主镜像）
sudo PUSH=0 ALLINONE_REPO=local/iqe-allinone TAG=demo bash deploy/build_allinone.sh
#    产物：local/iqe-allinone:demo（只留在本地，不推 Harbor；PUSH=0 就是跳过推送；tag 可自取，本文示例用 demo）

# ② 起容器（PG:5432 / RabbitMQ:5672+15672 / 编排层 8080→宿主 18080 / agent 8101-8112）
sudo docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 \
  local/iqe-allinone:demo

# ③ 等 ~20s 验活。注意：/readyz 只反映编排层，不包含 agent 状态：
sudo docker exec ci-allinone curl -s http://127.0.0.1:8080/readyz; echo
#    期望：单行 JSON，例如
#    {"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"...","degraded_config":false}

# ④ 逐个验 12 个 agent（端口 8101–8112，期望 12 行 200）：
sudo docker exec ci-allinone sh -c 'for p in $(seq 8101 8112); do echo -n "$p "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:$p/healthz; done'

# ⑤ Web UI
sudo docker exec ci-allinone curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/ui/
#    期望：200（Vue SPA 挂在 /ui/，宿主浏览器开 http://127.0.0.1:18080/ui/）

# ⑥ 触发一轮全链路（mock 剧本跑 3 个 case）
curl -s -X POST http://127.0.0.1:18080/api/scan \
  -H 'Content-Type: application/json' -d '{"scenario":"new_failure","cases":3}' | head -c 300; echo
#    期望：{"scan_id":"...","status":"done","counts":{"observed":3,...,"cases_created":3,...},"cases":[...],"observations":[...]}
#    注意：cases_created 嵌在顶层 counts 里，不是顶层键
```

**容器内可执行命令**（都已打进镜像，`sudo docker exec -it ci-allinone sh` 进入后直接跑；带 `-h` 可看用法）：

| 命令 | 说明 |
|---|---|
| `demo-pipeline` | 直接跑默认 5 步链路演示 |
| `mock-inject-triage` | L2 直发：向任一 agent 发 1 条命令（用法 `mock-inject-triage -h`，详见 agent-验证实操.md §4） |
| `ci-selfcheck` | 直接跑离线自检，期望 145 断言全过 |
| `ci-db-migrate` | 幂等建库建表；容器启动时已自动跑过；手动重跑需带 `PG_DSN` 环境变量 |
| `ci-broker-setup` | 幂等建 RabbitMQ 账号/队列；启动时已自动跑过；支持 `--dry-run` / `--verify` 只读核对 |

---

## 3. 接入你的 agent（最小骨架）

替换 mock 只需改**你的 `handler(ctx)`**，队列/账号/routing key 一律不动。
完整步骤（含拷容器、改权限、加 PG_DSN 等 4 个坑）见 [agent-接入指南.md](agent-接入指南.md)。最小骨架：

```python
import asyncio
from iqe_agents.runtime import AgentRuntime, Ctx

async def handler(ctx: Ctx) -> dict:
    # 业务入参在 ctx.env["payload"]["input"]，case_id 在 ctx.env["case_id"]（ctx 没有 .input/.case_id 属性）
    # 产出符合你 stage 输出契约的 dict
    ...

asyncio.run(AgentRuntime("<stage>", handler, modes=["<mode>"]).run())
# 收 q.agent.<stage>.<mode>（账号 ci_agent_<stage>_<mode>）→ 处理 → 发 q.orch.<stage>.<mode>
```

> 两条易错点（实测踩过）：① `handler` 必须 `async def`，同步函数收第一条消息就崩；
> ② `run()` 是异步协程，顶层必须 `asyncio.run(...)` 包起来，否则进程直接退出（报 `coroutine ... was never awaited`）。

---

## 4. 三层测试（改完 agent 必须过这三层）

> 三层递进：**L1 不连 infra（秒级）→ L2 单 stage 直发（12 agent 在跑）→ L3 全链路（交付前）**。
> "infra"= 依赖的外部服务（RabbitMQ/Postgres）。改一行 handler 不该拉 12 个 agent，所以**先 L1**；只有 L1 绿了才进 L2/L3。
> **本文只给三层判定口径；L1/L2 的详细命令 + 全 12 逐个 + 底层代码链路 + 代码级 mock agent（triage 参考）+ /ui/ops 计数器读法 + RabbitMQ 账号，全在 [agent-验证实操.md](agent-验证实操.md)。**

### L1 · handler 单测（无 MQ/PG，离线秒级）

纯函数：造一个 `Ctx`（含 input）→ 调 `handler(ctx)` → 断言 output 过你 stage 的**输出契约**。
样例已落在 `agents/tests/test_l1_my_handler.py`（以 `triage.classify` 为例，你的 stage 换 import 名 + stage/mode 即可）。

**两种跑法，效果等价**（L1 不连任何 infra，所以宿主机、容器都行）：

```bash
# 跑法 A：宿主机（开发期最快——改 handler 立即验证，不碰容器）
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator
.venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -q
# 期望：2 passed（output 过契约 + 缺 case_id 抛 Blocked 边界）

# 跑法 B：容器内（全程在容器里做，不依赖宿主机 .venv）
#   镜像已装 pytest（见 deploy/allinone/Dockerfile 的 pytest 安装段）；测试文件不在 site-packages，需先拷进容器
sudo docker cp agents/tests/test_l1_my_handler.py ci-allinone:/tmp/
sudo docker exec ci-allinone python -m pytest /tmp/test_l1_my_handler.py -v
# 期望：2 passed, 1 warning
#   那个 warning 是 PytestUnknownMarkWarning（容器里没注册 pytest.mark.unit），正常，不影响结果
```

> **为什么默认推荐跑法 A（宿主机）？** L1 的价值就是"不连 infra、秒级"——你改的是自己 handler（在仓库里），
> 宿主机 `.venv` 已装 pytest，改一行立即验证、不用碰容器。跑法 B 是给"只有一台机器、想全程在容器里"的场景。
> 两个要点：`Ctx(db=MagicMock(), fixtures=Fixtures(cfg.fixtures_dir))`，把 `ctx.evidence` patch 成 async no-op（不真写 PG）；
> 用 `validate_stage_contract("<stage>","output")` + `jsonschema.validate` 卡 output。

### L2 · 单 stage 直发（12 agent 在跑，只测你的）

直发 1 条命令到你的 `q.agent.<stage>.<mode>`，看你 agent 消费 + 结果进 `q.orch` + PG 证据落地：

```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
# 输出：sent #1/1  case_id=DEMO-xxxx  routing_key=ci.cmd.triage.classify
#       共发 1 条 → q.agent.triage.classify

# 看队列被即时 drain（在线 agent prefetch=1，消息一到就被取走）
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged \
  | grep -E 'q\.(agent|orch)\.triage\.classify'
# 期望：两队列 ready/unacked 都是 0（被消费完；agent 处理中的那一瞬间会短暂非 0，属正常）

# 看 PG 证据落地（agent 处理时写了 evidence）
sudo docker exec ci-allinone sh -c \
  "PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres -d ci_triage -t -A \
    -c \"select case_id,kind from evidence order by created_at desc limit 3;\""
# 期望：刚才的 case_id 有 triage_note / skill_card / distilled_log 等行

# 看编排层确实收到了 agent 的结果（关键判定）
sudo docker exec ci-allinone sh -c \
  'grep result_consumed /var/log/ci-triage/orchestrator.log | tail -2'
# 期望：{"event":"result_consumed","stage":"triage","case_id":"DEMO-...","status":"ok"}
```

> **小白注意**：L2 直发时（没有"在飞"的 case），编排层日志会**同时出两行**、同一个 key：
> `result_consumed`（INFO）和 `result_without_pending`（WARNING）。
> WARNING 只表示"收到结果但没有在飞 case 等着它"，是 L2 直发的预期现象，**不是错误**。
> 判定时取**与你 case 前缀（DEMO-…）匹配的那条** `result_consumed`（`tail -1` 可能取到别的 stage 的）。

> 编排层收结果的两条观察线（任一即可证"agent 发的确实到了编排层要收的队列"）：
> ① 日志 `/var/log/ci-triage/orchestrator.log` 的 `result_consumed`（逐条，含 stage/case_id/key/status/age_ms）
> ② `/metrics` 的 `ci_results_inbound_total{stage="<stage>.<mode>"}` 增量
> **全通判定 = 你的 stage 出了 1 条与你 case 匹配的 `result_consumed`。**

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
# 期望（默认剧本 8 阶段；其余 4 个 mode 依闸门裁决/剧本条件路由，非必走）：
# triage.classify / reviewer.gate1 / reproduction.evidence / regression.check /
# regression.bisect / reviewer.gate3 / ticketing.create / reporting.case 全 done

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
make test          # 单测 + 契约，全绿（截至 commit 1b3fd4a：220 passed；数量随提交变，以实际输出为准）
make selfcheck     # 12 mode 145 断言全过（实际输出"断言总数：145（8 Agent / 12 个 mode）…结果：全部通过"）
make gen-check     # modes_detail 最新 + nodes.json 一致 + stamp 12 mode
make lint          # 注意：实际是 ruff check --fix（边查边自动修）。当前树遗留 4 处小问题，
                   # 首跑会自动改 2 个文件弄脏工作树，跑完看 git status；只想查不想改就用
                   # .venv/bin/python -m ruff check orchestrator/src agents/src tests demos
make typecheck     # mypy 有 94 个存量错误，此命令恒以 "Error 1" 收尾——只要输出 "Found N errors"
                   # 且 N ≤ 94 就算通过，make 报红属预期，别当门禁失败
```

---

## 6. 踩坑（别再发现一遍）

| 坑 | 事实 | 对策 |
|---|---|---|
| allinone 容器 `wait -n` | **任一 agent/orchestrator 子进程退出 → 容器立刻停**（fail-fast 设计） | 别 `kill` 单个 agent 来"造堆积"；堆积/in-flight 观察只能在 agent 在线时发命令看 unacked 闪现，不能 STOP/TERM 任一 agent。容器停了就按 §2② `sudo docker run` 重起，数据在 PG/RabbitMQ 里不会丢 |
| PG 直连账号 | `ci_orch` 是 **RabbitMQ 账号**（见 §1 凭据表），不是 PG 角色；Postgres 里没有任何 `ci_*` 角色，用 `psql -U ci_orch` 必然 `password authentication failed` | 连 PG 一律用 `psql -h 127.0.0.1 -U postgres` + `PGPASSWORD=ci-demo-pass`（与编排层同账号，127.0.0.1 走密码认证） |
| 编排层日志路径 | 真实在 `/var/log/ci-triage/orchestrator.log` | 别找 `/opt/iqe/logs`（不存在） |
| `stage_runs` 无 `created_at` | 该表排序列不是 created_at（psql 直接查会报 `column "created_at" does not exist`） | 用 `group by case_id` 或 `order by stage,mode` |
| demo-pipeline/ci-selfcheck 命令不存在 | allinone 镜像**已内置**这两个 console script；若你的容器是早期 build（脚本加入前）没有 | `command -v demo-pipeline` 没有就 `deploy/build_allinone.sh` 重建镜像再起容器 |
| `/ui/agents` 页 | 是**契约设置页**（`GET /api/agents/contracts`，12 条），不是实时队列 | 实时队列看 RabbitMQ 管理台 15672（ci_integration/ci-demo-pass）或 `rabbitmqctl` |

---

## 7. 一句话总结

**这是编排演示系统：12 个 agent 按 `stage.mode` 独立部署，替换 mock 只改 `handler`，三层测试（L1 单测 → L2 单 stage 直发 → L3 全链路）验证你接入的 agent 正确。**
