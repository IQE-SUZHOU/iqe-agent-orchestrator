# 本地 Docker 部署问题记录 — iqe-agent-orchestrator (dev_red)

> 目标：在本机部署「全自包含演示镜像」（PG + RabbitMQ + 编排层 + 8 Agent 单容器），
> 并梳理 8 个 Mock Agent 的调试步骤。
> 仓库：`github.com/IQE-SUZHOU/iqe-agent-orchestrator` 分支 `dev_red`（本地已 clone 到 `iqe-agent-orchestrator/`）。

## 0. 结论

可以本地部署。仓库自带全自包含演示镜像方案（`deploy/allinone/`），`docker run` 一条命令即可
在容器内拉起 Postgres + RabbitMQ + 编排层 + 8 个 Agent 共 9 个进程，**无需集群中间件、
无需 Harbor 推送**（`PUSH=0` 只本地构建）。

## 1. 部署方式（本机推荐路径）

### 1.1 构建（本地只构建，不推 Harbor）

```bash
cd iqe-agent-orchestrator
# 方式 A：用仓库脚本（默认 REPO 指向 Harbor，PUSH=0 时跳过推送，但 REPO 必须含 -allinone 字样，脚本有防呆门禁）
PUSH=0 ALLINONE_REPO=local/iqe-allinone TAG=dev bash deploy/build_allinone.sh
# 方式 B：直接 docker build（等效，绕开脚本的仓库门禁）
docker build -f deploy/allinone/Dockerfile -t local/iqe-allinone:dev .
```

注意：`deploy/build_allinone.sh` 里有一段防呆——`ALLINONE_REPO` 默认取
`$HARBOR_REGISTRY/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone`，
若指向非 `*-allinone` 仓库会直接 `exit 1` 拒绝构建/推送（防止演示镜像覆盖生产主镜像）。
本机部署时传 `ALLINONE_REPO=local/iqe-allinone` 或直接用 `docker build`。

### 1.2 运行

```bash
docker run -d --name ci-allinone \
  -p 18080:8080 -p 15672:15672 \
  -v ci-pg:/var/lib/postgresql -v ci-mq:/var/lib/rabbitmq \
  local/iqe-allinone:dev
# 就绪（9 个进程 + 迁移全部完成）
curl -s localhost:18080/readyz
# 跑一次完整外部分支
curl -s -XPOST localhost:18080/api/scan \
  -H 'content-type: application/json' -d '{"scenario":"new_failure","wait":true}'
# UI
open http://localhost:18080/ui/
```

`deploy/allinone/entrypoint.sh` 按 PG → RabbitMQ → vhost/9 账号 → 编排层 `/readyz` → 8 Agent
的顺序拉起，**任一步失败立即以非 0 退出**（不会假活）。容器数据无 volume 时 `docker rm` 即清空。

### 1.3 验证

| 项 | 命令 | 期望 |
|---|---|---|
| 就绪 | `curl -s localhost:18080/readyz` | `nodes_version` 非空、无 `degraded_config` |
| UI | `curl -sI localhost:18080/ui/` | 200，`cache-control: no-cache` |
| 场景 | `curl -s localhost:18080/api/scenarios` | 19 个 ci_feed 场景 |
| 外部全链 | `POST /api/scan {"scenario":"new_failure","wait":true}` | `t1→g1→e1→c1→b1→k1→g3→p1` 结案 closed |
| MQ 管理台 | `http://localhost:15672`（`ci_integration` / `CI_DEMO_PASS`） | guest 已被废，用 ci_integration |
| PG | `docker exec ci-allinone psql -U postgres -d ci_triage -c 'select status,count(*) from cases group by 1'` | 有 closed 记录 |

## 2. 遇到的问题记录

| # | 问题 | 原因 | 对策 |
|---|---|---|---|
| P1 | `docker` 直接 `permission denied`（连只读命令都拒） | 用户 `zhyuan` 在 `docker` 组（gid 115）里，但当前 shell 的 session 没继承该组（`id` 不显示 115） | 用 `sudo -n docker …`（本机 sudo 免密）；或新登录一次让组生效；或 `newgrp docker` |
| P2 | `build_allinone.sh` 拒绝本地构建（`ALLINONE_REPO 指向 iqe-allinone-local:dev，不是 *-allinone 仓库 → 拒绝推送`） | 脚本防呆门禁：REPO 必须匹配 `*-allinone`，防止演示镜像推成生产 latest | `ALLINONE_REPO=local/iqe-allinone`（含 allinone 字样），或绕过脚本直接 `docker build -f deploy/allinone/Dockerfile` |
| P3 | 构建耗时约 3–6 分钟 | apt 装 postgresql + rabbitmq-server + erlang 是主要耗时 | 用 buildx 缓存 / 复用已有镜像层 |
| P4 | 容器内 PG / RabbitMQ 进程以 root 启动，python 9 进程降权到 UID 10001 | `pg_ctlcluster` / `rabbitmq-server` 需要切系统用户 | 不要把这个镜像塞进 `runAsNonRoot: true` 的生产命名空间 |
| P5 | 数据无持久化（`docker rm` 清空） | allinone 为演示件，无 volume | 需要留存挂 `/var/lib/postgresql` 与 `/var/lib/rabbitmq` |
| P6 | 演示口令明文默认 `ci-demo-pass` | 本地/评审环境 | 改口令 `-e CI_DEMO_PASS=xxx`（PG 与 MQ 同源） |
| P7 | guest 账号被 `harden_mq` 随机口令 + 清权限，重启容器后 `setup_broker`（guest/guest）会 401 | 幂等守卫 `broker_provisioned` 用 `rabbitmqctl`（走 erlang cookie，不受口令影响）判断拓扑是否已配好，配好就跳过 | 无需处理；这是 entrypoint 内置防死锁 |
| P8 | `docker run` 本机 18080 被本机服务占用 | 端口冲突 | `docker ps` 查占用，换 `-p 18081:8080` 并同步 `ORCH_BASE_URL` |
| P9 | 容器内 psql 需 root（`runuser -u postgres`） | allinone 镜像内 PG 以系统用户跑 | `sudo docker exec ci-allinone runuser -u postgres -- psql -d ci_triage ...` |

## 2.1 本机实跑结果（2026-12-01，分支 dev_red，HEAD `0e99f9b`）

- 构建：`sudo docker build -f deploy/allinone/Dockerfile -t local/iqe-allinone:dev .` 成功，镜像 1.04 GB，无报错。
- 运行：`docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 local/iqe-allinone:dev`，`/readyz` 1s 内 200：
  `{"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"2026-11-27.2","degraded_config":false}`。
- 9 进程就绪：编排层 8080 + 8 Agent 8101–8108 全部 `/healthz` 200（`{"status":"ok","ready":true}`）。
- UI `GET /ui/` 200；`GET /api/scenarios` 返回 19 个 ci_feed 场景 + 各 stage 夹具场景。
- 端到端：
  - `POST /api/scan {"scenario":"new_failure","wait":true}` → 3 case，外部全链结案 `closed`；
  - `POST /api/scan {"scenario":"mixed","wait":true}` → 内部分支 `t1→g1→r1→v1→g2→p1` 全 done，`closed`。
- PG：`select status,count(*) from cases group by 1` → `closed 6`。

## 3. 调试 12 阶段 / 8 Agent 的步骤梳理

### 3.1 先理解对应关系

「12 个 agent」实际是 **12 个阶段（stage）由 8 个 Mock Agent × 13 个 mode 承载**：

```text
阶段 1  Monitor(scan)          →  ci.cmd.monitor.scan
阶段 2  Triage(classify)      →  ci.cmd.triage.classify
阶段 3  Reviewer(gate1)       →  ci.cmd.reviewer.gate1     闸门 1：internal / external 分流
   ├ internal: 4a Remediation(fix) → ci.cmd.remediation.fix
   │            5a Reproduction(verify) → ci.cmd.reproduction.verify
   │            6a Reviewer(gate2) → ci.cmd.reviewer.gate2  闸门 2：复核「修复 + 验证」
   └ external: 4b Reproduction(evidence) → ci.cmd.reproduction.evidence
                5b Regression(check) → ci.cmd.regression.check
                6c Regression(bisect) → ci.cmd.regression.bisect
                7b Ticketing(create) → ci.cmd.ticketing.create
                8b Reviewer(gate3) → ci.cmd.reviewer.gate3  闸门 3：复核工单
阶段 9  Reporting(case|daily) → ci.cmd.reporting.case|daily
```

| Agent（`ci-agent-*`） | mode | 阶段 | 队列 | prefetch（=并发度） |
|---|---|---|---|---|
| `ci-agent-monitor` | `scan` | 1 | `q.agent.monitor` | 1 |
| `ci-agent-triage` | `classify` | 2 | `q.agent.triage` | 4 |
| `ci-agent-reviewer` | `gate1`/`gate2`/`gate3` | 3 / 6a / 8b | `q.agent.reviewer` | 4 |
| `ci-agent-remediation` | `fix` | 4a | `q.agent.remediation` | 2 |
| `ci-agent-reproduction` | `evidence`/`verify` | 4b / 5a | `q.agent.reproduction` | 4 |
| `ci-agent-regression` | `check`/`bisect` | 5b / 6c | `q.agent.regression` | 2 |
| `ci-agent-ticketing` | `create` | 7b | `q.agent.ticketing` | 2 |
| `ci-agent-reporting` | `case`/`daily` | 9 | `q.agent.reporting` | 2 |

每个 Agent 只做三件事：**订阅自己的命令队列 → 按 `payload.mode` 跑剧本 → 把 result 发回总线**。
它不决定下游（星型拓扑，编排层决定），业务 HTTP 只有 `/healthz`（端口 8101–8108，顺序同上）。

### 3.2 调试前置

1. 容器跑起来且 `/readyz` 就绪（见 §1.3）。
2. 离线自检（不连 MQ/DB，145 项断言，<1s）——**先跑通再调剧本**：

   ```bash
   # 在容器里跑
   docker exec -it ci-allinone bash -lc 'cd /build; python -m iqe_agents.tools.selfcheck'
   # 或本地 venv（需 make install-dev）
   ci-selfcheck
   ```

   离线自检覆盖：13 个 mode × 场景 + 19 份 CI feed + 计划契约与语义。
   剧本是纯函数 `async def handler(ctx: Ctx) -> dict`，全部输入来自 `ctx.env`/`ctx.db`/`ctx.fixtures`/`ctx.kb`，
   脱离总线可单测——这就是 selfcheck 的机制。

### 3.3 单 Agent 调试（最小闭环）

以 `triage` 为例（其余 7 个同理，换 stage/mode/夹具即可）：

1. **看契约**：`agents/src/iqe_agents/common/data/schemas/stage-contracts.json`
   —— mode 归属与 input/output JSON Schema 的唯一权威。`validate_stage_contract(stage, which, mode)`
   传 mode 才启用单 mode 约束。
2. **看剧本**：`agents/src/iqe_agents/<stage>/playbook.py`（`handler(ctx)`）。
3. **看入口**：`agents/src/iqe_agents/<stage>/main.py`（装配 `AgentRuntime` + playbook）。
4. **离线跑一个 mode**：

   ```python
   # 伪代码：脱离 MQ/DB 直接喂剧本
   from iqe_agents.<stage>.playbook import handler
   from iqe_agents.runtime import Ctx
   ctx = Ctx(stage="<stage>", env={...}, scenario="new_failure", db=MemoryDB(), fixtures=Fixtures())
   out = await handler(ctx)
   validate_stage_contract("<stage>", "output", mode="<mode>")
   ```

   或直接 `docker exec -it ci-allinone bash -lc 'cd /build; python -m iqe_agents.tools.selfcheck --stage triage'`
   （selfcheck 支持按 stage 过滤，见 `tools/selfcheck.py`）。
5. **在线发一条命令**（验证总线 + 幂等 + 发布）：
   - 通过编排层触发整条链（推荐）：`POST /api/scan {"scenario":"<ci_feed>","wait":true}`；
   - 或手工往 `q.agent.<stage>` 塞一条合法信封（`ci.cmd.<stage>.<mode>`），用
     `POST /api/ops/inject`（`duplicate_command` / `bad_command`）验证幂等与 DLQ。
6. **看结果**：
   - `curl -s localhost:18080/api/cases` / `/api/cases/{id}/trace`（时间线）
   - `docker exec ci-allinone tail -n 80 /var/log/ci-triage/agent-<stage>.log`
   - `docker exec ci-allinone rabbitmqctl -p ci list_queues -q name messages consumers`（队列水位/消费者数）
   - `docker exec ci-allinone psql -U postgres -d ci_triage -c 'select * from stage_runs where stage='"'"'<stage>'"'"' order by started_at desc limit 5'`

### 3.4 端到端场景调试（12 阶段全链）

19 个 `ci_feed` 场景覆盖各分支（`docs/operations.md` §6 有期望矩阵）：

| 场景 | 验证 |
|---|---|
| `new_failure` | 外部全链 `t1→g1→e1→c1→b1→k1→g3→p1`，closed |
| `mixed` | 内部分支 `t1→g1→r1→v1→g2→p1`，closed |
| `needs_info` | 闸门 1 `needs_info → jump t1` 回炉一轮后 approve |
| `insufficient` | 闸门 1 连续 3 轮 needs_info → `reject(loop_exhausted)` |
| `reject` | 闸门 1 直接 reject → `closed_rejected` |
| `timeout` | `e1` 第 1 次 late、第 2 次 timeout（60s×2）→ blocked |
| `not_reproducible` | 复现结论 `no`，仍走 5b→6c→7b→8b→9 |
| `duplicate` | 工单 `linked_duplicate`（OST-2211）→ gate3 approve |
| `unknown_low_confidence` | 置信度 0.30 → gate1 3 轮后 reject |
| `llm_warming` / `llm_invalid` | LLM 计划命中 / 非法降级 `s2_full`（degraded） |
| `blocked_no_machine` | `e1` 报 `source_unavailable` → blocked |
| `many_errors` | 5 个 case 并发：driver 外部 / test 内部 / apt-repo 内部 … |
| `all_success` / `known_issue_noise` | 无新增 case / 全抑制 |

触发：

```bash
curl -s -XPOST localhost:18080/api/scan -H 'content-type: application/json' \
  -d '{"scenario":"<场景名>","wait":true}'
# 非阻塞：
curl -s -XPOST localhost:18080/api/scan -H 'content-type: application/json' -d '{"scenario":"<场景名>"}'
# 查收敛
curl -s localhost:18080/api/cases | python -m json.tool
```

集成测试（真实链路，9 进程 + MQ + PG）：

```bash
ORCH_BASE_URL=http://127.0.0.1:18080 make test-integration   # 容器外跑；43 项
```

### 3.5 调参（环境变量，改完必须重启进程——env 无热更新）

| 变量 | 默认 | 调试用途 |
|---|---|---|
| `MOCK_SCENARIO` | `default` | 指定剧本分支（也可由命令 `scenario_hint` 覆盖） |
| `MOCK_DELAY_MS` | `150:500` | 模拟耗时（`lo:hi` 毫秒）；调试想快就 `0:0`（**必须 `lo:hi`，写 `0-0` 会静默回落默认**） |
| `MOCK_FAILURE_RATE` | `0.0` | 注入随机失败，验证重试与 DLQ |
| `NOISE_THRESHOLD` | `0.85` | triage/monitor 噪声抑制阈值 |
| `REPRO_ENABLED` / `REPRO_MAX_RUNS` | `true` / `3` | 复现开关与重跑次数 |
| `TICKET_BACKEND` / `TICKET_AUTOCREATE` | `jira-mock` / `true` | 工单桩与是否真建单 |
| `MAX_REVIEW_LOOPS` | `2` | 闸门回炉上限 |
| `STAGE_TIMEOUT_S` / `STAGE_MAX_ATTEMPTS` | `30` / `2` | 阶段超时与重试（`timeout` 场景 e1=60s） |
| `SCAN_STARTUP_DELAY_S` | `3600` | Agent 晚就绪宽限期，防首轮误判 timeout |

### 3.6 换真实实现要改哪里（架构文档 §8 的替换点）

| Agent | 替换点 |
|---|---|
| monitor | `_load_feed` → Jenkins REST（`builds` / `wfapi` + JUnit），签名算法不变 |
| triage | LogDistiller 之后接模型判定；知识库换向量检索 |
| reviewer | 机械预检保留（护栏），模型只填 `quality_scores` 与 `notes` |
| remediation | git 工作区改动 + ADO REST + 变更审批流 |
| reproduction | Jenkins Lockable Resources 锁机 + 触发重跑 + 抓 console + 指纹比对 |
| regression | 基线库查询 + 逐提交触发流水线二分 + 提交元数据关联 |
| ticketing | Jira REST（`POST /issue`、issue links） |
| reporting | 报告模板与推送渠道（邮件/IM），`kb_writes` 逻辑不变 |

剧本签名 `handler(ctx) -> dict` 与契约 `stage-contracts.json` 都不变——换的是数据来源，不是骨架。

## 4. 调试 8 Agent 的标准流程（速查）

```
离线 → 在线 → 排障
┌─────────────┐   ┌──────────────────────────┐   ┌──────────────────────────────────┐
│ ci-selfcheck │ → │ POST /api/scan <scenario> │ → │ tail 日志 / rabbitmqctl / psql  │
│ 145 断言全绿  │   │ wait=true 同步等收敛        │   │ 看 stage_runs / evidence / dlq   │
└─────────────┘   └──────────────────────────┘   └──────────────────────────────────┘
```

- 单 Agent：selfcheck 过滤 stage → 离线喂剧本 → 在线 `/api/ops/inject` / `/api/scan` 触发。
- 全链：`new_failure`（外部）+ `mixed`（内部）+ `needs_info`（回炉）+ `insufficient`（reject）+ `timeout`（超时重试）。
- 看消息：`docker exec ci-allinone rabbitmqctl -p ci list_queues -q name messages consumers`。
- 看死信：`curl -s localhost:18080/api/dlq`（毒消息：schema 不合法 / mode 不属于本 stage / TTL 过期）。
- 看证据：`psql -d ci_triage -c 'select * from evidence order by created_at desc limit 10'`。
- 幂等四层：`msg_dedup`（消息级）/ `stage_runs`（阶段级）/ `tickets.external_key`（副作用级）/ 发布先于 ack（发布级）。

## 3.7 Agent 与 RabbitMQ 的「收发过程」（总线机制）

### 3.7.1 拓扑（`agents/src/iqe_agents/common/bus.py:29` `AGENT_QUEUES`）

```text
              [ci.cmd] (topic)                    [ci.result] (topic)
                │                                     ▲
  编排层 publish                               编排层 consume
  routing_key = ci.cmd.<stage>.<mode>          q.orch.results 绑 ci.result.*
                │ 路由匹配                          ▲
                ▼ 绑定键 ci.cmd.<stage>.#           │
   q.agent.<stage>  ← 该 stage 的 Agent consume      │
                │ Agent publish_result              │
                │ routing_key = ci.result.<stage> ──┘
                │
   [ci.dlx] ← q.agent.<stage> 的 x-dead-letter（毒消息）
```

- 每个 Agent 只订阅**自己**的队列 `q.agent.<stage>`（绑定键 `ci.cmd.<stage>.#`，通配 `#` 让一个 Agent 收
  该 stage 的**所有 mode**，由 `payload.mode` 决定走哪段剧本）。8 队列、各 1 消费者。
- `prefetch`（`AGENT_QUEUES` 第 3 项）= 该 Agent 并发度：aio-pika 对每条消息起一个 handler 协程，
  `prefetch>1` 时慢任务（如 reproduction 的 45s 剧本）不堵队列里其他 case。

### 3.7.2 Agent「收」一条命令（`agents/src/iqe_agents/runtime.py:131` `AgentRuntime._handle`）

入口 `agents/src/iqe_agents/<stage>/main.py`：`ci-agent-<stage>` = `AgentRuntime("stage", handler).run()`。
`run()`：`wait_ready(60)` → `DB.create()` → `bus.connect(declare=False, prefetch=…)` →
**passive 声明**队列（只校验存在，拓扑由编排层建，Agent 无 declare 权限）→ 起 `/healthz` →
`consume_agent()`（`queue.consume(self._handle, no_ack=False)`，**不自动 ack**）。

`_handle(message)` 逐条（顺序即设计文档 §10）：

| 步骤 | 事件 | 说明 |
|---|---|---|
| 1 解信封 | `load(message.body)` → `envelope.schema.json` | 失败 → `ci_stage_results_total(rejected)` + `nack_to_dlq` |
| 2 过滤 | `msg_type!="command" or stage!=self.stage` → **ack 丢弃** | 队列只绑本 stage，正常不会进错 |
| 3 TTL | `age_ms > ttl_ms` → 回 `make_result(status="expired")` 后 ack | 过期不重跑 |
| 4 幂等层2 | `db.has_result(key)` 已有 done → ack（`dedup_skip layer=result`） | 重复投递 |
| 5 幂等层1 | `db.claim(key, stage)` 抢锁；抢不到 → ack（`dedup_skip layer=claim`） | 并发抢占 |
| 6 入参契约 | `_validate_input` 按 `stage-contracts.json` 校 `payload`（mode 必须传，启用单 mode 约束） | 失败 → `nack_to_dlq` |
| 7 跑剧本 | `output = await self.handler(ctx)`（各 Agent 的 `playbook.py`） | 异常 → `retryable`（交编排层重试） |
| 8 出参软校验 | `_check_output` 违反**只告警不阻断** | 观察 Mock 与契约漂移 |
| 9 发结果 | `make_result(status=ok\|blocked\|retryable)` → `bus.publish_result` | 见 3.7.3 |
| 10 ack | 发布成功 `message.ack()`；**发布失败不 ack → broker redeliver → 幂等层吸收** | 先发布后 ack |

### 3.7.3 Agent「发」结果（`agents/src/iqe_agents/common/bus.py:83` `Bus.publish_result`）

```python
exch.publish(RESULT_EXCHANGE, f"ci.result.{command['stage']}", body,
             message_id=body["msg_id"], correlation_id=body["correlation_id"],
             headers={"idempotency_key":…, "case_id":…, "attempt":…})
```

- 走 `ci.result`，routing key `ci.result.<stage>`；`q.orch.results`（绑 `ci.result.*`）+ 审计队列收到。
- **publisher confirm**：`channel(publisher_confirms=True)`（`bus.py:120`），aio-pika 的 `publish`
  会等到 broker 的 confirm 才返回——这就是「先等 confirm 再 ack」的保证来源。
- 编排层 `dispatch.py:_on_result`（`orchestrator/.../dispatch.py:251`）按 `idempotency_key` 从
  `self.pending` 取出进程内 `asyncio.Future` 并 `set_result`，`dispatch` 的 `await wait_for(fut)` 解开。

### 3.7.4 编排层「发」命令 + 等（`orchestrator/.../dispatch.py:107` `BusGateway.dispatch`）

```python
env = make_command(stage, action=mode, payload={"mode":mode,"input":payload}, …)
key = env["idempotency_key"]            # = case_id:step_id:attempt（全链路灵魂）
fut = loop.create_future(); self.pending[key] = fut
await self.bus.publish(CMD_EXCHANGE, f"ci.cmd.{stage}.{mode}", env, …)
result = await asyncio.wait_for(fut, timeout)   # 阻塞等 Agent 回发
```

`idempotency_key = f"{case_id}:{step_id}:{attempt}"`（`envelope.py:make_command`）：命令、结果、
`stage_runs` 表、编排层 `pending` 字典都用同一个 key。

### 3.7.5 动手调试「收发过程」

```bash
# A. 实时收发日志（最直接）
sudo docker exec -it ci-allinone sh -c \
  'tail -f /var/log/ci-triage/agent-<stage>.log | grep -E "cmd_consumed|result_published|dedup_skip|_invalid|violation"'
sudo docker exec -it ci-allinone sh -c \
  'tail -f /var/log/ci-triage/orchestrator.log | grep -E "cmd_published|result_consumed|step_result"'

# B. 队列水位 / 消费者（验证「收」是否阻塞；messages>0 且消费者不动 = 该 stage 卡住）
sudo docker exec ci-allinone sh -c 'rabbitmqctl -p ci list_queues -q name messages consumers state'

# C. 往某队列塞一条命令（验证 发命令→Agent 收→Agent 发回→编排层收 闭环）
# /api/ops/inject（app.py:497）走 publish_command_only，只投不等：
#   - kind=bad_command：mode 写成 bogus_mode → Agent 入参契约校验失败 → DLQ（reason=contract_violation）
#   - kind=duplicate_command：publish_times=3 同 key → 首条跑剧本、后两条 dedup_skip(layer=claim)
# 注意：inject 的默认 payload 缺 stage-contracts 的必填字段（如 triage.classify 需 signature），
#       即使"正常"命令也会 input_contract_violation → DLQ。要真正跑通剧本，用 /api/scan 带 scenario。
curl -s -XPOST localhost:18080/api/ops/inject -H 'content-type: application/json' \
  -d '{"kind":"duplicate_command","case_id":"manual-1","stage":"triage","mode":"classify","step_id":"t1","attempt":1,"publish_times":1}'
curl -s -XPOST localhost:18080/api/ops/inject -H 'content-type: application/json' \
  -d '{"kind":"bad_command","case_id":"bad-1","stage":"triage","step_id":"t1","attempt":1}'
curl -s localhost:18080/api/dlq    # 看死信：stage / idempotency_key / reason / left(body,600)

# D. 单 Agent 离线喂「收」的一半（绕过总线，直接 _handle / playbook.handler，selfcheck 即此机制）

# E. 验证「发布后 ack」与 redeliver：调 MOCK_FAILURE_RATE / MOCK_DELAY_MS，观察 retryable 被编排层重试
#    （attempt=2），重复投递被 dedup_skip 吸收。
```

## 3.8 编排层侧的 UI / 协同：inject 后能看到什么

`/api/ops/inject` 是**故障注入演示端点**（演示幂等与 DLQ），它 `publish_command_only` 只投不等，
所以它注入的 case 没有真正的 case 实体（不走 `cases` 表、不建 plan），UI 上不会多出 case。
它产生的可观察物：

| 观察点 | 命令 / 位置 | 注入后看到什么 |
|---|---|---|
| Agent 日志 | `tail /var/log/ci-triage/agent-<stage>.log` | `cmd_consumed`（收到）→ `input_contract_violation`（缺字段）/`dedup_skip`（重复） |
| 死信表 | `curl localhost:18080/api/dlq` | `stage=triage`、`reason=contract_violation: 'classify' was expected`（bad_command）或 `'signature' is a required property`（缺字段） |
| UI `/ui/` 统计页 | `GET /api/stats` | `stage_runs` 计数 +1（注入时 `stage_run_open`），`dlq` 行数 +1 |
| UI 时间线 | `/api/cases/{id}/trace` | 仅对真实 case 有效；inject 的伪 case 不在 `cases` 表 |

### Agent 开发与编排层的协同设计（业务侧视角）

1. **队列/账号是契约，不是私有**：`q.agent.<stage>`、`ci_agent_<stage>` 账号、`ci.cmd.<stage>.#`
   绑定键都由 `setup_broker.STAGES` 同源生成（`bus.py:AGENT_QUEUES`）。业务实现某 stage 时，
   **复用同一队列名/账号/绑定键**，编排层无需改任何代码即可发现新实现。
2. **幂等键是协同核心**：业务 Agent 收命令时按 `idempotency_key`（`case_id:step_id:attempt`）做幂等；
   结果发回时必须原样带回该 key，编排层 `pending` 字典才配得对（`dispatch.py:251`）。
3. **先发布后 ack**：业务 Agent 实现「发 result 成功（publisher confirm）才 ack」，
   发布失败不 ack → broker redeliver → 幂等层吸收重复（`runtime.py:267` 的顺序）。
4. **毒消息进 DLQ**：schema 不合法 / mode 不属于本 stage / TTL 过期 → `nack(requeue=False)`
   进 `q.dlq`（`bus.py:nack_to_dlq`），**绝不回错误**（不变量 5）。
5. **业务 Agent 的 HTTP 面**：只有 `/healthz`（端口 81xx），无鉴权、不对外；联调全靠
   `POST /api/scan`（触发全链）+ `/api/ops/inject`（故障注入）+ `/api/dlq`（看死信）。

## 4.1 Agent 开发者快速上手联调（新人 30 分钟版）

> 视角：你是要**接/改某个 stage 的 Agent**（比如 triage），和编排层联调。
> 不假设你熟悉本仓库。下面是一条可执行路径，每步都有「看什么算对了」。

### Step 1 · 建立心智模型（5 min，只读文档不改代码）

只需记住 4 个事实：

1. **你只跟自己的队列说话**。`q.agent.<stage>` 是你的命令队列；`ci_agent_<stage>` 是你的账号。
   编排层把命令 publish 到 `ci.cmd.<stage>.<mode>`，路由到 `q.agent.<stage>`，你消费它；
   你把 result 发回 `ci.result.<stage>`，编排层从 `q.orch.results` 收走。**你不决定下游是谁**（星型拓扑）。
   （见 §3.7.1）
2. **契约是唯一真源**。`common/data/schemas/stage-contracts.json` 定义你的 stage 有哪些 mode、
   每个 mode 的 input/output 长什么样。你**收**的命令要符合 input，你**发**的 output 要符合 output。
   不符合 → 进 DLQ，编排层不会接。
3. **你的「智能」是剧本 `playbook.py` 的纯函数**：`async handler(ctx: Ctx) -> dict`。
   所有输入来自 `ctx.env`（命令信封）、`ctx.db`（状态库）、`ctx.fixtures`（夹具/剧本分支）、`ctx.kb`。
   它可脱离总线单测——这就是 selfcheck 能离线跑的原理。
4. **你只写 `evidence` 表**，业务表（cases / stage_runs / reviews / …）全由编排层收到你的 result 后写。
   所以联调你要盯的是「我的 output 有没有被编排层正确消费」，而不是「业务表怎么变」。

### Step 2 · 读懂你那个 stage 的契约（5 min）

```bash
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator
# 看 triage 有哪些 mode、input/output 形状（以 triage 为例；换成你的 stage）
python3 -c "import json;print(json.dumps(json.load(open('orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json'))['stages']['triage'],ensure_ascii=False,indent=1))"
# 看你的剧本怎么消费 input、怎么产出 output
sed -n '98,200p' agents/src/iqe_agents/triage/playbook.py
# 看入口怎么把剧本装进 Runtime
cat agents/src/iqe_agents/triage/main.py
```

**看什么算对了**：你能回答「triage.classify 收哪些必填字段、产出哪些字段、下游 gate1 读哪个字段做分流」。
triage 的 answer：必填 `case_id/source/job/signal`；产出 `rca/confidence/path/triage_note` + 4 类证据；
gate1 读 `path`（internal/external）做分流。

### Step 3 · 离线跑通 selfcheck（5 min，不连 MQ/DB）

```bash
sudo docker exec -it ci-allinone bash -lc 'cd /build; python -m iqe_agents.tools.selfcheck --stage triage'
# 期望：triage 那组 PASS + 末尾「结果：全部通过」
```

**看什么算对了**：145 断言全绿。这一步证明你的剧本↔契约咬合没问题，**还没碰总线**。

### Step 4 · 在线触发全链，盯你的 stage（10 min）

```bash
# 触发含 triage 的场景（new_failure=external 分支，mixed=internal 分支）
curl -s -XPOST localhost:18080/api/scan -H 'content-type: application/json' -d '{"scenario":"new_failure","wait":true}'
# 你的 stage 在编排层视角的阶段记录（status/latency）
sudo docker exec ci-allinone runuser -u postgres -- psql -d ci_triage \
  -c "select left(case_id,12) cid,mode,status,latency_ms from stage_runs where stage='triage' order by started_at desc limit 5"
# 你的剧本产出的证据
sudo docker exec ci-allinone runuser -u postgres -- psql -d ci_triage \
  -c "select kind,count(*) n from evidence where stage='triage' group by 1 order by 2 desc"
# 下游怎么消费你的 output（gate1 读 triage 的 path 做分流）
sudo docker exec ci-allinone runuser -u postgres -- psql -d ci_triage \
  -c "select gate,verdict,count(*) n from reviews where gate=1 group by 1,2"
```

**看什么算对了**：`stage_runs` 里 triage 全 `done`；`evidence` 里有你的 4 类 kind；`reviews` 里 gate1 有裁决（说明你的 output 被下游接住了）。

### Step 5 · 改剧本 / 改契约后重验（按需）

| 改了什么 | 跑什么 | 期望 |
|---|---|---|
| 剧本 `playbook.py` 逻辑 | `selfcheck --stage triage` | 全绿 |
| 契约 `stage-contracts.json`（加/改字段） | `python tools/gen_modes_detail.py && make sync-common && make selfcheck && python -m pytest -m contract` | 全绿 |
| 节点语义（`tools/gen_nodes_v1.py` 三张映射表） | `make gen-check` | `nodes.json 与代码一致` |
| 真实链路（编排层+8 Agent 在跑） | `LOCAL_INFRA=1 ORCH_BASE_URL=http://127.0.0.1:8080 make test-integration` | 43 passed |

### Step 6 · 排障定位（出错时）

```bash
# 1. 你的 Agent 日志：收到没？跑了没？发出去没？
sudo docker exec -it ci-allinone sh -c 'tail -n 40 /var/log/ci-triage/agent-triage.log | grep -E "cmd_consumed|result_published|dedup_skip|_invalid|violation"'
# 2. 编排层日志：我的 result 被谁消费？Future 配上了没？
sudo docker exec -it ci-allinone sh -c 'tail -n 40 /var/log/ci-triage/orchestrator.log | grep -E "cmd_published|result_consumed|step_result"'
# 3. 队列水位：messages>0 且消费者不动 = 你卡住了
sudo docker exec ci-allinone sh -c 'rabbitmqctl -p ci list_queues -q name messages consumers state'
# 4. 死信：毒消息（schema 不合法 / mode 不属于本 stage / TTL 过期）
curl -s localhost:18080/api/dlq
```

**常见 3 类错**：
- `input_contract_violation`：你收到的命令缺契约必填字段（编排层发的 input 不合规，或你契约加严了没同步编排层）。
- `result_published … status=retryable`：你剧本抛异常了，编排层会重试（attempt=2）。
- 编排层 `step_result … status=timeout`：你太慢（超 `STAGE_TIMEOUT_S`），调 `MOCK_DELAY_MS` 或优化剧本。

### 新人联调心法（一句话版）

> **离线 selfcheck 验「剧本↔契约」咬合 → 在线 `/api/scan` 验「编排层消费你的 output」→
> 改完跑 `gen-check`/`contract` 拦漂移 → 出错先 grep 三个日志 + 查 DLQ/队列水位。**
> 你只负责「发对命令形状 + 收对 output 形状 + 先发布后 ack」，下游怎么接是编排层的事。


