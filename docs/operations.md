# CI Staging 分诊系统（12 个 mode Agent + 编排层，可演示实现）

业务口径来自总体流程图：**12 个阶段、两条分支、三道闸门**。12 个阶段就是 12 个 mode，**mode 是交付单元**：
一个 mode 一个 Agent 进程（12 个进程，端口 8101–8112，靠 `AGENT_MODE` 认领自己的剧本；代码仍按 8 个 stage 目录归组）；
1 个编排层（Python + LangGraph）负责分流、路由、记账与收敛，**1 + 12 = 13 个进程**。
为什么按 mode 拆而不是按 stage：见 `docs/architecture/12-队列按mode拆分与跨团队强制边界.md`。

Agent 之间**只通过 RabbitMQ 通信**，编排层用**封存计划**驱动执行；Agent 业务逻辑是 mock（夹具驱动），
但消息拓扑、计划解析/校验、分支路由、幂等、超时重试、闸门回炉、DLQ、记账全部是真的。

数据库与消息队列**复用集群里已有的服务**：只新增 RabbitMQ 的 vhost `ci` 与 Postgres 库 `ci_triage`。

```text
1 Monitor(scan) ─► 2 Triage(classify) ─► 3 Reviewer(gate1) ─┬─ internal ─► 4a Remediation(fix)
                                                            │              ─► 5a Reproduction(verify)
                                                            │              ─► 6a Reviewer(gate2) ─┐
                                                            └─ external ─► 4b Reproduction(evidence)
                                                                           ─► 5b Regression(check)
                                                                           ─► 6c Regression(bisect)
                                                                           ─► 7b Ticketing(create)
                                                                           ─► 8b Reviewer(gate3) ─┤
                                                                                                   ▼
                                                                              9 Reporting(subtask | daily)
```

---

## 1. 30 秒上手（本机，连集群现有中间件）

```bash
cd /home/amd/sut-target-os/python_langraph_os_demo/code
VENV=../.venv/bin/python
cp deploy/secrets.env.example deploy/secrets.env && chmod 600 deploy/secrets.env   # 填真实口令，见 §11

# 1) 建 vhost / 13 个 broker 账号（1 个 ci_orch + 12 个 ci_agent_<stage>_<mode>）/ 权限（幂等，可反复跑）+ 建库（自动跑 migrations）
$VENV -m iqe_orchestrator.tools.setup_broker --mgmt http://127.0.0.1:15672   # 本机 dev_infra 起的 broker 是 15673
$VENV -m iqe_orchestrator.migrate

# 2) 起 1 个编排层 + 12 个 Agent（一进程一 mode，共 13 个进程）
LOG_DIR=/tmp/ci-run bash scripts/run_local.sh

# 3) UI / API
open http://127.0.0.1:8080/            # 任务台账 + 封存计划 + 实时进度
curl -s http://127.0.0.1:8080/api/scenarios | $VENV -m json.tool

# 4) 端到端验收（覆盖 19 个 ci_feed 场景）
set -a; . deploy/secrets.env; set +a
ORCH_BASE_URL=http://127.0.0.1:8080 $VENV -m pytest -m integration -q
```

本机端口：编排层 `8080`；Agent `8101..8112` 按 mode 排（端口与账号都写死在 `bus-queues.json` 的 `modes` 表，
`run_local.sh` 按表起进程，`AGENT_MODE` 认领）：
`monitor.scan(8101) / triage.classify(8102) / reviewer.gate1(8103) / reviewer.gate2(8104) / reviewer.gate3(8105) /
remediation.fix(8106) / reproduction.evidence(8107) / reproduction.verify(8108) / regression.check(8109) /
regression.bisect(8110) / ticketing.create(8111) / reporting.subtask(8112)`
（只暴露 `/healthz`，没有业务 HTTP）。

`run_local.sh` 启动前会**预检这 13 个端口**：上一轮没退干净时直接报出被占用的端口和进程，
而不是让编排层 bind 失败后被看门狗连锁杀掉整栈。

`run_local.sh` 默认连：RabbitMQ `10.100.200.12:5672`（集群 `infra-database/rabbitmq`）、
Postgres `10.96.75.0:5432`（`infra-database/postgres`）。可用 `AMQP_HOST_LOCAL` / `PG_DSN` / `ORCH_PORT` 覆盖。
连库用**本系统专属角色** `ci_triage_app`，不用集群共享的 `postgres` 超户（见 §11）。

离线自检（不连 MQ；`graph_smoke` 只要一个 Postgres 存 checkpoint）：

```bash
$VENV -m iqe_agents.tools.selfcheck                  # 143 项断言：8 stage 剧本 / 12 个 mode / 19 份 ci_feed / 计划语义
$VENV -m iqe_orchestrator.tools.graph_smoke          # 状态机 + 计划层，FakeGateway，13 个场景
$VENV -m iqe_orchestrator.tools.api_contract_check   # 离线断言 /api/* 响应形状（Vue SPA 契约；空库 + 合成数据用 --empty）
```

> `ci-selfcheck` 是同一入口的 console script（与 `python -m iqe_agents.tools.selfcheck` 等价）。

---

## 2. 目录

| 目录 | 内容 |
|---|---|
| `orchestrator/src/iqe_orchestrator/common/` | 共用底座的**真源**：`bus.py`（按 `data/bus-queues.json` 的 `modes` 表声明与收发 39 条队列）、`bus_config.py`（那份配置的唯一读写口）、`db.py`、`envelope.py`（命令/结果/事件信封 + 幂等键）、`llm_config.py`（LLM 配置文档：校验/解析/sha/兜底拉取）、`contracts.py`（stage/mode 契约）、`kb.py`（知识库检索）、`config.py` `paths.py`、`mock.py`（夹具）、`health.py`、`logs.py`、`data/{schemas,workflows,fixtures}` |
| `agents/src/iqe_agents/common/` | 上面这份底座的**字节级副本**（`make sync-common` 同步，`tests/contract/test_common_parity.py` 门禁），Agent 侧禁止手改 |
| `agents/src/iqe_agents/runtime.py` | Agent 消费循环：mode/形状校验 + 队列 (stage,mode) 对账 → 四层幂等 claim → 跑剧本 → 发布 result → ack |
| `agents/src/iqe_agents/<stage>/` | 按 stage 归组的 `main.py`（入口）与 `playbook.py`（按 `payload.mode` 分派的剧本）；**进程一 mode 一个**，`AGENT_MODE` 决定走哪段剧本；`triage/skills/` 是三份 SKILL 提示卡 |
| `orchestrator/src/iqe_orchestrator/` | `app.py`（HTTP API + SPA 聚合接口）、`web.py`（Vue SPA 静态托管 `/ui/*`）、`graph.py`（状态机 + TaskEngine：按 step_id 存输出、按 `on.<verb>` 路由）、`dispatch.py`（下发/等待/DLQ 归档）、`plan.py`（注册表 + LLMPlanner + V0–V9）、`scan.py`、`scheduler.py`、`reporting.py`、`migrate.py`、`migrations/001_init.sql` |
| `orchestrator/src/iqe_orchestrator/common/data/workflows/` | 内置计划注册表：`s1_observe_only` / `s2_full` / `s3_test_no_repro` |
| `orchestrator/src/iqe_orchestrator/common/data/fixtures/` | mock 数据源：`ci_feed/*.json`（19 个 Monitor 场景）、`known_issues.json`、`triage/`、`reviewer/`、`remediation/`、`repro/`、`regression/`、`ticketing/`、`reporting/`、`plans/`（LLM 计划夹具） |
| `orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json` | **权威契约**：8 个 stage 的 mode 归属与 input/output JSON Schema（两侧副本必须一致） |
| `tests/integration/test_e2e_monitor_scenarios.py` | 端到端验收（真 MQ + 真 DB + 真 13 进程） |
| `scripts/` | `run_local.sh`（起 13 个进程：1 编排 + 12 mode）、`sync_common.sh`、`check_secrets.sh` |
| `tools/`（包内） | `orchestrator/src/iqe_orchestrator/tools/`：`setup_broker.py`、`graph_smoke.py`、`api_contract_check.py`；`agents/src/iqe_agents/tools/selfcheck.py` |
| `deploy/` | `build_image.sh`（构建+推 Harbor）、`deploy_image.sh`（**只部署 orchestrator**：apply `00-infra` + `20-orchestrator`，Secret 里写 `AMQP_ORCH` + 12 个 `AMQP_<STAGE>_<MODE>`）、`deploy.sh`（二者串联）、`k8s/00-infra.yaml`、`k8s/20-orchestrator.yaml`、`k8s/21-agents.yaml`（**一 mode 一个 Deployment 的 mock agent 清单**，由 `tools/gen_agents_yaml.py` 从 bus-queues.json 生成，仅作参考、流水线不 apply）、`jenkins/` 两条流水线 |

---

## 3. 消息拓扑（星型，broker 权限强制；队列按 mode 拆分，见 architecture/12）

```
              ┌───────────────── ci.cmd (topic) ─────────────────┐
              │ ci.cmd.<stage>.<mode>  精确绑定，无任何 # 通配   │
              ▼        ▼         ▼        ▼        ▼       ▼     ▼
        q.agent.monitor.scan  q.agent.triage.classify  q.agent.reviewer.gate1|gate2|gate3
        q.agent.remediation.fix  q.agent.reproduction.evidence|verify  q.agent.regression.check|bisect
        q.agent.ticketing.create  q.agent.reporting.subtask          —— 12 条命令队列
              │ 各 mode 进程干完活发 ci.result.<stage>.<mode>（回程只有编排层能消费）
              ▼
        ci.result → q.reply.<stage>.<mode>（12 条回程队列，编排层一 mode 一 consumer）
                  ↘ q.audit.results ← ci.result.#（审计镜像，7d TTL，无消费者）
        ci.event → q.audit.events ← ci.event.#（审计镜像，30d TTL；事件不再被任何队列消费）
        ci.cfg → q.cfg.<stage>.<mode> ← ci.cfg.llm.<stage>.<mode>（12 条配置队列，
                 x-max-length=1 + drop-head：队列里永远只有最新一份 LLM 配置）
        任何 nack(requeue=False) / TTL 过期 → ci.dlx → q.dlq（死信键 ci.dlq.<stage>.<mode>）
```

**对外合同 37 条** = 12 条命令 `q.agent.<stage>.<mode>` + 12 条回程 `q.reply.<stage>.<mode>`
+ 12 条配置 `q.cfg.<stage>.<mode>` + 1 条死信 `q.dlq`；
**broker 上实际 39 条**，多出的 2 条是审计镜像（`q.audit.results` / `q.audit.events`）——它们不参与合同，
12 个团队谁都不该去读它。旧的 `q.orch.results` / `q.orch.events` **已删除**：前者被 12 条 `q.reply.*` 取代，
后者实测 `_on_event` 只计数打日志、不驱动状态图，事件只留审计镜像。权威清单在
`{agents,orchestrator}/src/*/common/data/bus-queues.json` 的 `modes` 表（两份字节相同，下表是它的快照）。

| mode | 命令队列 ← 绑定键（exchange `ci.cmd`） | 回程队列 ← 绑定键（exchange `ci.result`） | prefetch | 端口 / 账号 |
|---|---|---|---|---|
| `monitor.scan` | `q.agent.monitor.scan` ← `ci.cmd.monitor.scan` | `q.reply.monitor.scan` ← `ci.result.monitor.scan` | 1 | 8101 / `ci_agent_monitor_scan` |
| `triage.classify` | `q.agent.triage.classify` ← `ci.cmd.triage.classify` | `q.reply.triage.classify` ← `ci.result.triage.classify` | 4 | 8102 / `ci_agent_triage_classify` |
| `reviewer.gate1` | `q.agent.reviewer.gate1` ← `ci.cmd.reviewer.gate1` | `q.reply.reviewer.gate1` ← `ci.result.reviewer.gate1` | 4 | 8103 / `ci_agent_reviewer_gate1` |
| `reviewer.gate2` | `q.agent.reviewer.gate2` ← `ci.cmd.reviewer.gate2` | `q.reply.reviewer.gate2` ← `ci.result.reviewer.gate2` | 4 | 8104 / `ci_agent_reviewer_gate2` |
| `reviewer.gate3` | `q.agent.reviewer.gate3` ← `ci.cmd.reviewer.gate3` | `q.reply.reviewer.gate3` ← `ci.result.reviewer.gate3` | 4 | 8105 / `ci_agent_reviewer_gate3` |
| `remediation.fix` | `q.agent.remediation.fix` ← `ci.cmd.remediation.fix` | `q.reply.remediation.fix` ← `ci.result.remediation.fix` | 2 | 8106 / `ci_agent_remediation_fix` |
| `reproduction.evidence` | `q.agent.reproduction.evidence` ← `ci.cmd.reproduction.evidence` | `q.reply.reproduction.evidence` ← `ci.result.reproduction.evidence` | 4 | 8107 / `ci_agent_reproduction_evidence` |
| `reproduction.verify` | `q.agent.reproduction.verify` ← `ci.cmd.reproduction.verify` | `q.reply.reproduction.verify` ← `ci.result.reproduction.verify` | 4 | 8108 / `ci_agent_reproduction_verify` |
| `regression.check` | `q.agent.regression.check` ← `ci.cmd.regression.check` | `q.reply.regression.check` ← `ci.result.regression.check` | 2 | 8109 / `ci_agent_regression_check` |
| `regression.bisect` | `q.agent.regression.bisect` ← `ci.cmd.regression.bisect` | `q.reply.regression.bisect` ← `ci.result.regression.bisect` | 2 | 8110 / `ci_agent_regression_bisect` |
| `ticketing.create` | `q.agent.ticketing.create` ← `ci.cmd.ticketing.create` | `q.reply.ticketing.create` ← `ci.result.ticketing.create` | 2 | 8111 / `ci_agent_ticketing_create` |
| `reporting.subtask` | `q.agent.reporting.subtask` ← `ci.cmd.reporting.subtask` | `q.reply.reporting.subtask` ← `ci.result.reporting.subtask` | 2 | 8112 / `ci_agent_reporting_subtask` |

队列参数沿用拆分前现值：`x-message-ttl=3600000`、`x-dead-letter-exchange=ci.dlx`、
`x-dead-letter-routing-key=ci.dlq.<stage>.<mode>`。prefetch 原按 stage 取值、拆到 mode 后逐条继承——
注意 reviewer 的 4 变成了三个进程各 4，**并发上限实际提高了**，验收时盯住这点。

* **第三段就是 mode，且只此一段**：`dispatch` 发命令时 `action = mode`，payload 固定 `{"mode": …, "input": …}`；
  每条命令队列只绑自己那一个精确键，`ci.cmd.<stage>.#` 这类通配**全部去掉**——通配等于把一个团队的
  报文抄给另一个团队。投一个名单里没有的 mode（比如手滑的 `ci.cmd.triage.gate9`）→ exchange 无绑定 →
  发布用 `mandatory=True`，broker 原路退回，编排层计数 `ci_cmd_unroutable_total` 并写一行死信台账
  `unroutable_command`，这一步直接失败，**不静默**。
* **回程也 per-mode**：`ci.result.<stage>.<mode>` → `q.reply.<stage>.<mode>`，回执在 broker 上就带着作者
  身份，不再挤一条全体结果队列；配对仍用 `idempotency_key`。Agent 对 `ci.result` 只有 `write`，
  **无权声明回程队列**——落点由 routing key 决定，mode 写错的回执同样不可路由。
* **消费侧双向对账**：消费时用「队列名推出的 (stage,mode)」与「信封里的 (stage,mode)」比对，不一致 →
  `nack(requeue=False)` → `q.dlq`，reason `queue_mode_mismatch`。防"投对队列但信封写错 mode"与反向冒充。
* **Agent 不能互相下命令**：`ci_agent_<stage>_<mode>` 账号 `write` 只有 `ci.result`，`read`/`configure`
  只有自己那条 `q.agent.<stage>.<mode>`——别的团队的队列连 `basic.get` 都发不出去。
  配置队列 `q.cfg.<stage>.<mode>` 只额外给 **read**（消费走 `get_queue` 不声明拓扑，configure 刻意不含）；
  `ci.cfg` 的 write 只有编排层。
* **Monitor 不是 plan step**：由 Scheduler 或 `POST /api/scan` 触发，幂等键 `<run_id>:scan:1`，
  对应 `stage_runs` 行：`scan_id` 非空，`task_id` 填的是**下发触发 id** `task_<ts32>_<rand16>`（它不占 `tasks` 表行）。
  007 之前的历史行是 `case_id IS NULL`（旧列名，已废弃）。
* **只有编排层声明拓扑**（`declare=True`）；Agent 侧 `passive=True`，队列不存在就报错。

### 权限矩阵（`tools/setup_broker.py`，实测校准过）

权限表从 `bus-queues.json` **逐个名字**生成精确 alternation 正则，不写 `q.agent.[a-z]+` 这种结构式通配——
队列名带点，结构式正则要么匹配不上，要么把权限边界变成「取决于我怎么写正则」而不是取决于合同。

| 账号 | configure | write | read |
|---|---|---|---|
| `ci_orch` | 5 个 exchange + 全部 39 条队列（`q.agent.*` `q.reply.*` `q.cfg.*` `q.dlq` `q.audit.*`） | `ci.cmd` `ci.cfg` `ci.event` `ci.dlx` + 全部队列 | 5 个 exchange + 全部 39 条队列 |
| `ci_agent_<stage>_<mode>`（12 个） | 仅自己的 `q.agent.<stage>.<mode>`（启动第一步的 `passive` 声明也要 configure；**不含** `q.cfg.*`） | 仅 `ci.result` | 自己的 `q.agent.<stage>.<mode>` + 自己的 `q.cfg.<stage>.<mode>`（配置消费走 `get_queue`，只要 read） |

> **实测坑**：RabbitMQ 把 `queue.bind` 判为「对该队列的 **write** + 对该 exchange 的 **read**」。
> 编排层是唯一做绑定声明的单元，所以它必须对全部队列（含 12 条 `q.agent.*`、12 条 `q.reply.*`
> 与 12 条 `q.cfg.*`）有 write、对 `ci.cmd` / `ci.cfg` 等 exchange 有 read，否则 `ACCESS_REFUSED`。**星型约束仍然成立**：只有 `ci_orch`
> 对 exchange `ci.cmd` 与 `ci.cfg` 有 write。
> **passive 声明也要 configure**：mode 账号没拿到自己队列的 configure 时，403 发生在进程启动第一步
> （`declare_queue(passive=True)`），而不是第一次投递——报错提前是好事，但要认得它。
> **本代新增配置队列后的升级动作**：老 broker（上一代 setup_broker 建的）必须**重跑**
> `tools/setup_broker.py`——它会补建 12 条 `q.cfg.*`、给 `ci_orch` 补 `ci.cfg` 权限、给 12 个 mode
> 账号补各自配置队列的 read。allinone 镜像的 `entrypoint.sh` 已把「provision 检查」升级为同时校验
> `ci_orch` 权限里有没有 `ci.cfg`，缺了就自动重跑，老卷无需人工。

### LLM 配置推送与回滚（v1.2.0 新增）

配置真源是 PG 表 `config_revisions` 的 `kind='llm'` 行（复用既有表，无新迁移）。发布 = 校验 →
落库新版本 → 物化到 `.plans/llm/current.json` → 换内存指针 → 逐 mode 往 `ci.cfg` 发一条
**同一份**控制消息（`msg_type=control`，`correlation_id=cfg:llm_config:<version>`）。

```bash
# 发布（整份覆盖；agents 段按 "<stage>.<mode>" 覆盖 defaults）
curl -sX POST http://127.0.0.1:8080/api/llm/config -H 'Content-Type: application/json' -d '{
  "defaults": {"provider": "openai", "base_url": "https://…/v1", "api_key": "sk-…", "model": "qwen-max"},
  "agents":   {"triage.classify": {"model": "qwen-turbo"}, "monitor.scan": {"enabled": false}}
}'
# 取当前生效配置（agent 侧兜底拉取用的也是它；api_key 只有这里和 MQ 里是明文）
curl -s http://127.0.0.1:8080/api/llm/config
# 历史（api_key 一律打码 ***）与回滚：把历史内容原样再 POST 一次 = 新版本
curl -s 'http://127.0.0.1:8080/api/llm/config/history?limit=10'
```

要点：

* **最新版本语义两条腿**：MQ 侧 `q.cfg.*` 是 `x-max-length=1 + drop-head`，队列里永远只有最新一份；
  agent 消费按**内容指纹 sha** 收敛（与到达顺序无关，旧消息晚到也会被跳过）。HTTP 侧
  `GET /api/llm/config` 永远返回最新已发布代次。
* **agent 兜底拉取**：进程启动时拉一次，之后每 `LLM_PULL_INTERVAL_S` 秒（默认 300）拉一次，
  地址取 `ORCH_API_URL`（`scripts/run_local.sh` 与 allinone entrypoint 已导出）。MQ 断了只是晚一点
  收到，不是收不到；编排层发布时 MQ 失败也**不算发布失败**，响应里的 `mq` 字段逐 mode 标注
  `ok / unroutable / error:… / skipped`。
* **agent 没收到过任何推送**（从未发布过，或发布早于 agent 首次启动且 MQ 丢失）时，用进程环境变量
  里的旧 LLM 配置继续跑（`published=false` 降级），不会崩。
* **noop**：内容与当前生效版本相同 → 不落新行、不发 MQ，响应 `noop=true`。
* **回滚** = 把历史版本的完整内容重新 POST，产生新版本号（`YYYY-MM-DD.N` 递增），指针只在
  发布成功时切换；不是直接翻指针。
* 相关指标：`ci_llm_config_publish_total{result}`、`ci_llm_config_degraded_total`、
  `ci_llm_config_notify_total{mode_key,result}`。

---

## 4. 计划驱动的执行（编排层核心）

```
观测 → PlanResolver.match（workflows/*.yaml，按 -priority,key 排序）
        ├─ 命中 signal / job_pattern / job_not_pattern / signature_family_prefix → 实例化计划（source=workflow）
        └─ 未命中 → LLMPlanner（mock：fixtures/plans/<hint>.yaml，source=llm）
      → 同一个 JSON Schema(V0) + V1–V9 语义校验器
      → 校验两次都不通过 → 降级到内置安全网（s1_observe_only / s2_full / s3_test_no_repro），plans.degraded=true
      → 封存（plans 表存 YAML 原文 + sha256；/api/tasks/{task_id}/plan.yaml 可核对哈希）
      → 单一确定性执行器（LangGraph：resolve_plan → step → advance → finalize）
```

* 执行期**不再调用模型**：计划一旦封存就是确定的 YAML，重试/回炉/超时全部由执行器负责。
* **step 输出按 `step_id` 存放**：reviewer 在同一张计划里跑三道闸门，按 stage 存会互相覆盖。
* `next` 表达分支，`jump` 表达回炉（只能指向更早的 step，`max_loops` 限制次数）。

### 三份内置 workflow

| key | 命中条件 | 形状 |
|---|---|---|
| `s1_observe_only` | `signal=none`（priority 100） | `t1 → p1`（只观测，triage 后直接报告） |
| `s2_full` | `signal=error` 且 job 不是 `llm-plan-demo`（priority 100） | `t1 → g1`；internal：`r1 → v1 → g2 → p1`；external：`e1 → c1 →(regression) b1 → k1 → g3 → p1`；非回归 `c1 → k1` |
| `s3_test_no_repro` | 签名族前缀 `test:`（priority 150） | 同 s2_full，但**跳过 4b 受控复现**：external 从 `c1` 起 |

### 闸门结论与路由动词

| 闸门 | checks（`output.checks[].id`，即契约编号） | 结论 → 路由 |
|---|---|---|
| `gate1`（阶段 3） | `evidence_present` `triage_confident` `path_known` `loop_not_exhausted` | `approve`+`decision=internal\|external` → `r1` / `e1`；`needs_info` → `jump t1`（`max_loops: 2`）；`reject` → `end` |
| `gate2`（阶段 6a） | `fix_applied` `change_target` `verification_present` `fix_verified` `evidence_present` `loop_not_exhausted` | `approve` → `p1`；`rework` → `jump r1`；`reject` → `end` |
| `gate3`（阶段 8b） | `ticket_status` `ticket_sections` `owner_assigned` `duplicate_consistent` `loop_not_exhausted` | `approve` → `p1`；`needs_info` → `jump k1`；`reject` → `end` |

* 机械预检优先：低置信（`< 0.70`）、验证失败、缺段落时**恒为** `needs_info` / `rework`；
  夹具只能在机械结论为 `approve` 时把结论改严（或 `force`），不能把该拒绝的改成通过。
* `regression:check` 的路由动词是 `regression | not_regression`；其余 stage 用 `done`。
* `_route_for` 的顺序：`on.<verb>` 命中 → 分支；无 `on` → 顺序推进；只有 `on.done` → 兜底；都不命中 → `blocked`。
* 回炉会**清空下游输出**（按 step_id 删除），`review_loop_seq` 记录实际回炉次数；
  预算用完仍 `needs_info` → `reject(loop_exhausted)`。
* 结果状态映射：`ok→done`、`blocked→blocked`、`retryable/timeout→failed`；
  编排层超时先落 `failed`，Agent 迟到的结果把该行改判 `late`（不改变 task 结论）。
* task 终态只有三种：`closed` / `closed_rejected` / `blocked`。

### 幂等四层

| 层 | 机制 | 位置 |
|---|---|---|
| 1 消息级 | `msg_dedup(idempotency_key)` 抢占：同一命令重复投递只执行一次 | Agent `runtime.py` |
| 2 阶段级 | `stage_runs(idempotency_key)` UNIQUE + `already_done` 复用已有结论 | 编排层 `dispatch` / `graph` |
| 3 副作用级 | `tickets(task_id, backend)` UNIQUE（约束名仍是历史名 `uniq_tickets_subtask_backend`，007 没改它）；复现动作先查 backref | Agent 剧本 / DDL |
| 4 发布级 | 先 `publish` 拿到 confirm 再 `ack`；发布失败不 ack，让 broker redeliver | Agent `runtime.py` |

幂等键公式：`{task_id 或 run_id}:{step_id}:{attempt}`；`attempt` 在同一 task 生命周期内**单调递增**，
回放（`POST /api/tasks/{task_id}/replay`）复用同一份封存计划，但先用 DB 里该 task 的历史最大 attempt 播种，
保证新 attempt 更大、键全新（否则会被幂等层 1 当重复消息丢掉）。

---

## 5. Web UI 与 API

UI：`/`（任务台账 + 扫描）、`/ui/tasks/{task_id}`（计划、每个 step 的状态/尝试/耗时、trace 时间线、证据、三道闸门的复核卡）、
`/ui/plans`（计划注册表与已封存计划）、`/ui/health`（依赖与队列水位）。

| 端点 | 用途 |
|---|---|
| `GET /healthz` `GET /readyz` `GET /metrics` | 存活 / 就绪（k8s readinessProbe 用 `/readyz`）/ Prometheus 文本计数 |
| `POST /api/scan` `GET /api/scans` `GET /api/scenarios` | 触发扫描（`{"scenario":"new_failure","wait":true}`）/ 扫描历史 / 可用夹具场景 |
| `GET /api/tasks` `GET /api/tasks/{task_id}` `GET /api/tasks/{task_id}/trace` | task 台账 / 单条详情（含 progress、attempts、终态）/ 时间线 |
| `GET /api/tasks/{task_id}/plan` `GET /api/tasks/{task_id}/plan.yaml` | 封存计划 JSON / YAML 原文（含 `yaml_sha256`） |
| `POST /api/tasks/{task_id}/replay` | 复用同一计划重跑（新 attempt） |
| `GET /api/dispatches` `GET /api/trigger/{rand16}` `GET /api/scans/{scan_id}` | 下发批次台账 / 只记得最后 16 位时的反查 / 单轮巡检下钻 |
| `GET /api/plans` `GET /api/workflows` `GET /api/dlq` `GET /api/stats` | 计划库 / 注册表 / 死信详情 / 统计 |
| `POST /api/report/daily` `GET /api/daily-report?day=` | 触发生成日报 / 读取日报 |
| `POST /api/ops/inject` | 注入命令做故障演示：`duplicate_command`（验证幂等）/ `bad_command`（验证 DLQ） |
| `GET /api/llm/config` `POST /api/llm/config` | 当前生效的 LLM 配置（agent 兜底拉取入口）/ 发布新配置并逐 mode 推送（见 §3「LLM 配置推送与回滚」） |
| `GET /api/llm/config/history` `POST /api/llm/config/rollback` | 历史版本（api_key 打码）/ 回滚 = 把历史内容重发为新版本 |

---

## 6. 场景矩阵（本轮实测）

`fixtures/ci_feed/<scenario>.json` → `POST /api/scan {"scenario": "<scenario>"}`。
计数含义：`observed` = 扫到的 build 观测，`errors_promoted` = 升格建 task 的报错数，
`suppressed` = 被降噪/合并的观测数。

| 场景 | observed / promoted / suppressed | 建出的 task | 实测链路（stage:mode） | 终态 |
|---|---|---|---|---|
| `all_success` | 3 / 0 / 0 | 3（signal=none） | `triage:classify > reporting:subtask`（`s1_observe_only`） | closed ×3 |
| `new_failure` | 3 / 1 / 0 | 3 | error：`t1 > g1 > e1 > c1 > b1 > k1 > g3 > p1`（`s2_full` 外部） | closed |
| `known_issue_noise` | 3 / 0 / 3 | 0 | 全抑制，只留 Monitor 证据与计数 | — |
| `mixed` | 4 / 1 / 1 | 3 | error（toolchain 编译失败 → environment + internal）：`t1 > g1 > r1 > v1 > g2 > p1` | closed |
| `duplicate_merge` | 4 / 1 / 3 | 1 | 同签名族只留最大 build（`duplicate_merge_count`）；`test:*` → `s3_test_no_repro` 内部分支 | closed |
| `flaky_unstable` | 1 / 1 / 0 | 1 | `promoted_reason=unstable_result`；外部全链，复现结论 `flaky` | closed |
| `aborted_infra` | 1 / 1 / 0 | 1 | `ci-infra` → infrastructure（0.88）→ `s2_full` 内部分支 | closed |
| `many_errors` | 5 / 5 / 0 | 5 | driver → 外部；test → `s3` 内部；apt-repo → 内部；image-build / timeout → 外部 | closed ×5 |
| `blocked_no_machine` | 1 / 1 / 0 | 1 | `t1 > g1 > e1` 报 `source_unavailable` | blocked |
| `timeout` | 1 / 1 / 0 | 1 | `e1` 第 1 次 `late`、第 2 次 `timeout`（60s × 2） | blocked |
| `not_reproducible` | 1 / 1 / 0 | 1 | 复现结论 `no`，仍走 5b → 6c → 7b → 8b → 9 | closed |
| `needs_info` | 1 / 1 / 0 | 1 | `g1` needs_info → `jump t1` → 第 2 轮 approve → 外部全链；`loop_seq=1` | closed |
| `insufficient` | 1 / 1 / 0 | 1 | `g1` 连续 3 轮 needs_info → `reject(loop_exhausted)`；`loop_seq=2` | closed_rejected |
| `reject` | 1 / 1 / 0 | 1 | `g1` 直接 reject | closed_rejected |
| `duplicate` | 1 / 1 / 0 | 1 | 外部全链；工单 `linked_duplicate`（`OST-2211`）→ `gate3` approve | closed |
| `unknown_low_confidence` | 1 / 1 / 0 | 1 | 分诊置信度 0.30 → `triage_confident` 不通过 → 3 轮后 reject | closed_rejected |
| `llm_warming` | 1 / 1 / 0 | 1 | job 含 `llm-plan-demo` → 注册表不命中 → LLM 计划（`source=llm`）→ 外部全链 | closed |
| `llm_invalid` | 1 / 1 / 0 | 1 | LLM 计划故意非法 → 校验两次拒绝 → 降级 `s2_full`（`plans.degraded=true`） | closed |
| `source_unavailable` | 无夹具 | 0 | 扫描本身 `blocked`（`error.code=source_unavailable`），不出现在 `/api/scenarios` | — |

> 夹具命名约定：`context.mock_scenario` = 该 build 期望走的剧本名，Agent 取
> `fixtures/<stage>/<scenario>.json`，缺同名文件则回落 `default`。所以新增 ci_feed 场景时，
> 要同步补对应 stage 的同名夹具，否则语义会退化成 `default` 的 happy path。

---

## 7. 部署到 k8s（同一镜像，不同 command）

> **2026-11-30 起：线上只有 `orchestrator` 一个 Deployment。** 原先遗留的 8 个 `agent-*` 已
> `scale 0 → delete`（删除前快照在 jsd 机器 `/home/amd/.backups/ci-triage-agents-20261130/`），
> Agent 后续**由各业务自主对接自己的实现**；`deploy/k8s/21-agents.yaml` 降级为参考实现，
> **不要 apply** —— 那会把 mock 消费者重新拉起来，与业务实现抢同一批 `q.agent.<stage>.<mode>` 队列。
> 这份清单本身已按拆分后的口径重写：**12 个 Deployment**（一 mode 一个，各自 `AGENT_MODE` +
> per-mode 账号 `AMQP_<STAGE>_<MODE>`），由 `tools/gen_agents_yaml.py` 从 bus-queues.json 生成，
> **别手改**，改了配置重新生成。
> 配套：`00-infra.yaml` 的 `SCHEDULER_ENABLED` 已置 `"false"`（没 agent 接活，定时扫描只会产出
> 必然失败的 task）。Namespace `ci-triage` 现在 = `deploy/orchestrator` + `svc/ci-triage-ui`。

```bash
bash deploy/deploy.sh            # selfcheck → 打镜像 → 推 Harbor → 配置 MQ/DB → apply → 盯 rollout
# 可选：TAG=manual-01 bash deploy/deploy.sh   覆盖镜像 tag
```

* **部署单元**：`orchestrator`（Service `ci-triage-ui`，NodePort **30099**），镜像内同时含 Web UI
  （`/ui/*` 由 FastAPI 托管，见 `docs/architecture/11`）。历史上有过
  `agent-{monitor,triage,reviewer,remediation,reproduction,regression,ticketing,reporting}`
  —— 同一个镜像、不同 `command: ["ci-agent-<stage>"]`，现已从集群移除，仅 `21-agents.yaml` 留档。
* 镜像 tag 用 **内容哈希**（`YYYYMMDD-HHMM-<sha256(所有文件)>`）而不是 git hash：
  `python_langraph_os_demo/` 在 git 里是未跟踪目录，`git rev-parse --short HEAD` 恒定不变，
  同 tag 重推会让 Harbor / 节点用旧缓存。部署结束会打印 digest，作为回滚锚点。
* 镜像放在 Harbor 独立项目 **`iqe-agent-orchestrator`**（私有）：主镜像
  `172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:<tag>`。不用共享项目 `library`，
  这样推送凭证是项目级 robot，波及面只有本项目（见 §11）。
* 拉取用 `imagePullSecrets: harbor-pull`（由 `deploy.sh` 用 robot 账号生成）；只复用集群现有
  `infra-database/{rabbitmq,postgres}`（集群内 `rabbitmq.infra-database.svc.cluster.local:5672`、
  `postgres...:5432`；本机脚本走 ClusterIP `10.100.200.12` / `10.96.75.0`，见第 9 节）。
* 写进 k8s Secret 的 `PG_DSN` 用专属角色 `ci_triage_app`，`AMQP_*` 用 `ci_orch` 与 12 个 per-mode 账号
  （键名 `AMQP_ORCH` / `AMQP_<STAGE>_<MODE>`，如 `AMQP_REVIEWER_GATE2` → `ci_agent_reviewer_gate2`）；
  运行时不依赖任何共享超户。
* 探针：readiness `/readyz`、liveness `/healthz`；`orchestrator` 用 `Recreate` 策略
  （回执配对是进程内 Future，两个编排层同时消费 12 条 `q.reply.*` 会各丢一半回执）。
* 调度：orchestrator pod 带 nodeAffinity 只允许 `dell-r7625`（原因见第 9 节）。

### 7.1 全自包含演示镜像（`iqe-agent-orchestrator/iqe-agent-orchestrator-allinone`）

集群里这套是「无状态进程 + 外部 PG/MQ」；给评审/离线演示另有一个**单容器**口径：

```bash
PUSH=0 TAG=local-dev bash deploy/build_allinone.sh   # 只构建
bash deploy/build_allinone.sh                        # 构建 + 推 Harbor（含 :latest）
docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 \
  172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone:latest
```

* 容器内：Postgres 17 + RabbitMQ（vhost `/ci` + 13 个账号：1 `ci_orch` + 12 per-mode）+ 编排层 `:8080`
  + 12 个 Agent 进程 `:8101..8112`，
  由 `deploy/allinone/entrypoint.sh` 按 PG → MQ → 拓扑 → `/readyz` → Agent 的顺序拉起，任一步失败即退出（不「假活」）；
* 口令同源：`-e CI_DEMO_PASS=xxx` 同时改 PG 与 MQ 的口令；
* 实测（拆分前 9 进程口径，按新拓扑重建镜像后需重验）：`/readyz` 200、9 个 `/healthz` 全 200、
  `new_failure` 扫描跑完 11 步外部分支并结案；
* **与集群现有 Deployment 互斥**：两套 broker 同时消费 `q.agent.<stage>.<mode>` 会抢消息，
  要演练先 `kubectl -n ci-triage scale deploy --all --replicas=0`，再 apply `deploy/k8s/30-allinone.yaml`（本轮未 apply）。

### 7.2 版本与构建号（Version / Build Number）

线上出问题时第一个要回答的问题是「这个实例是哪一版、哪一次构建的」。答案是
`GET /api/config` 的 `build` 段，也是 Web UI **设置 → 关于** 里那几行。

| 概念 | 谁维护 | 长什么样 | 出处 |
|---|---|---|---|
| **Version** | 人手动 | `0.8.0`（semver） | 仓库根 `VERSION` 文件（唯一真源） |
| **Build Number** | 每次构建自动 | `20261204-1625-8191864-a675f11580e1` = `<时间>-<git 短 sha>[-dirty]-<12 位内容哈希>` | `tools/build_stamp.py build-number` |
| **镜像 tag** | 构建脚本拼 | `v0.8.0-20261204-1625-8191864-a675f11580e1` = `v<Version>-<Build Number>` | `deploy/build_image.sh` |

**构建号与镜像是恒等关系，不是"记一笔台账"**：构建号就是 tag 去掉 `v<Version>-` 之后那一段。
所以拿界面上那个构建号就能定位镜像：

```bash
make image-for-build N=20261204-1625-8191864-a675f11580e1   # Harbor 按 tag 搜 + digest
# 等价：python3 tools/find_image_by_build.py --build-number <构建号> [--allinone]
docker inspect --format '{{index .Config.Labels "io.iqe.build-number"}}' <image>   # 本地镜像侧核对
```

内容哈希不是装饰：**同 tag 重推 Harbor 时，节点上的旧镜像缓存不会失效**（registry 同 tag 覆盖不通知 kubelet）。
内容哈希变了，tag 就变，就不会出现"改了代码但节点还跑旧镜像"。

**怎么改版本**（只有这一条路，构建脚本只读不猜）：

```bash
make version                # 门禁：VERSION 与两处 pyproject、两处 __init__ 是否一致
make version-set V=0.9.0    # 一次改齐四处声明；非 semver 与版本回退都会被拒绝（--force 才允许回退）
make gen-check              # 已包含上面这道版本门禁，Jenkins 例检也会跑到
```

**运行时怎么拿到指纹**（优先级从高到低，取不到就是 `null`，绝不编值）：

1. 环境变量 `IQE_VERSION` / `IQE_BUILD_NUMBER` / `IQE_GIT_SHA` / `IQE_BUILT_AT` / `IQE_IMAGE`；
2. 镜像里的 `/etc/iqe/build_info.json`（Dockerfile 写在 `pip install` **之后**——这几个参数每次构建都变，放前面会让每次构建重装依赖）；
3. 包目录 `build_info.json`（自建镜像）；
4. 源码仓库的 `VERSION` + `git rev-parse`（本机 `make run-local` 走这条）。

`origin` 就报告它实际命中了哪一档：`env` / `image` / `source`。两个 Dockerfile 同时烘了 ENV 与指纹文件，
所以正式镜像里实测报 `env`（优先级就是上面那个顺序）；只烘文件不设 ENV 的自建镜像才报 `image`。
**本机源码运行 `build_number` 是 `null`**——
那次运行根本没打过镜像，界面写「没有构建号」，不拿 git sha 冒充构建号。
`fingerprint_broken: true` 是"指纹文件读坏了"，与"没读到"是两回事，界面会单独一行报出来。

Jenkins 侧：构建任务把 `##VERSION=` / `##BUILD_NUMBER=` 存成构建产物，标题写成 `#47 0.8.0`，
description 是完整 tag；部署段照旧吃 `IMAGE_TAG`。

---

## 8. 已知偏差与简化（演示范围）

1. **一个镜像多进程共用**，只换 `command`/`env`（2026-11-30 起线上只剩 `orchestrator` 一个
   Deployment，stage 时代的 8 个 Agent Deployment 已移除；镜像里仍保留 `ci-agent-*` console script，
   供本机 `scripts/run_local.sh`（一 mode 一进程，`AGENT_MODE` 认领）与业务参考实现使用）。
   设计上每个 mode 独立部署（12 个进程），演示期用一个镜像省掉 12 次构建；
   隔离靠 per-mode 队列与 broker 账号权限，不靠镜像。
2. **LLM 计划器是 mock**：`fixtures/plans/<hint>.yaml` 充当模型输出；真实 endpoint 通过
   `PLAN_LLM_ENDPOINT` / `PLAN_MODEL` 接入，接口形状不变。`MOCK_LLM_ENABLED=false` 可关掉。
3. **Agent 业务是 mock**：日志、复现结果、工单、闸门结论都来自 `fixtures/`；
   `TICKET_BACKEND=jira-mock`，`TICKET_AUTOCREATE=true`。
4. 工单/复核的**真实外部系统对接**、`workflows/*.yaml` 的评审流程、
   以及 `ci.event.*` 事件的下游消费者，都不在本演示范围内（见 `architecture/06-边界与待确认.md`）。

## 9. 实现期踩过的坑（改代码前先看）

* `workflows/*.yaml` 里路由键必须写 **`"on":`**（YAML 1.1 会把裸 `on` 解析成 `true`）。
* `bus.py`：aio-pika 10 的 `channel()` **没有** `confirm_timeout` 参数；`publish()` 会等 publisher confirm。
* **`/readyz` 必须存在**：`run_local.sh` 与 k8s `readinessProbe` 都打它；缺失时 `run_local.sh`
  会白等 60s 才启动 Agent，第一次定时扫描必然超时。
* 编排层消费结果的回调要 **`finally: await message.ack()`**：结果处理里抛异常又不 ack，
  配合 prefetch 会把那条 mode 的 `q.reply.<stage>.<mode>` 堵死，表现为「该 mode 的 step 全 timeout」
  （拆分前只有一条全体结果队列，堵一次全场卡死——这也是拆队列的理由之一）。
* `log_with(logger, level, event, **ctx)` 的事件名是位置参数：**不要**用 `event=` 作为 kwarg。
* asyncpg：`$1::date` 的参数必须是 `datetime.date`（`db.py` 的 `_as_date()`）；
  jsonb 读写要在 `DB.create` 与测试 `_fetch` 都设置 `json/jsonb` 文本 codec；
  **查询 jsonb 列拿到的是 `str`**，写脚本时必须先 `json.loads`。
* **SPA 托管：Starlette 1.x 的 `StaticFiles.get_response` 对未命中路径是 `raise HTTPException(404)`，不是返回 404 响应**：
  深链回退 index.html 必须 `except StarletteHTTPException`（判 `status_code == 404`），只判返回值会全 404。
  同时服务器前缀（`api` `healthz` `readyz` `metrics` `docs`）要先直接 404，不能被 index.html 接管，
  否则 `/api/*` 的 404 变 HTML，前端 JSON 解析炸。跑 `api_contract_check` 兜住。
* **`web-ui` 构建产物查找顺序**：`IQE_WEB_DIST` → `<cwd>/web-ui/dist` → 包内 `web_dist/`（镜像路径）；
  都没有时 `/ui/*` 不挂载，本地起服务前先 `make web-ui`（或 `cd web-ui && npm run build`）。
* **日报的“天”必须统一时区**：`created_at::date` 与本机日期（+8）对不上，跨天全 0。
  统一走 `common/dates.py` + `REPORT_TZ`，半开区间 `[day 00:00, day+1 00:00)`。
* DLQ 里"原始 routing key"要从 x-death 的 **`routing-keys`（数组）** 取，不是 `message.routing_key`
  （后者已经是 `ci.dlq.<stage>.<mode>`），RabbitMQ 4.3.6 实测。队列拆到 mode 后这个键自带 stage+mode，
  死信归因不用再猜了。
* **Dockerfile 的 `USER` 要写数字 UID**：`runAsNonRoot: true` 时 `USER appuser` 会被 kubelet 拒绝
  （`image has non-numeric user (appuser)`）。
* **`ErrImagePull: server gave HTTP response to HTTPS client`**：Harbor 走 HTTP(`172.31.0.3:7777`)，
  只有 `dell-r7625`、`jsd` 配了 insecure registry；用 nodeAffinity 绕开（正解是补 `certs.d`）。
* **`jsd` 当前 `DiskPressure=True`**，落上去的 pod 立刻 `Evicted`。
  清理驱逐残留：`kubectl -n ci-triage delete pods --field-selector=status.phase=Failed`。
* 本机连集群中间件：Postgres 走 ClusterIP `10.96.75.0:5432`（`172.31.1.15:5432` 会被 `pg_hba` 拒），
  RabbitMQ 管理台只能 `kubectl -n infra-database port-forward svc/rabbitmq 15690:15672`
  （`172.31.0.3:30094` 是 MinIO，不是 RabbitMQ）。
* Agent 的 `prefetch` 就是它的并发度（见 §3 表）：`prefetch=1` 时一个慢剧本（复现 sleep 75s）
  会把队列里别的 task 卡住。triage / reproduction / reviewer 各 mode 都是 4（reviewer 拆分后
  三道闸门各拿一份 4，不再共享）。
* 清理进程时 `pkill -f "run_local.sh"` 会匹配到自己的 `bash -c` 命令行把自己杀掉；
  用 `pkill -f "[r]un_local.sh"`，并且停止与启动分成两次调用。
* **从 6 Agent 扩到 8 Agent 后 broker 账号要补齐**：`ci_agent_reviewer/remediation/regression/ticketing`
  原先不存在，Agent 启动即 `ProbableAuthenticationError: ACCESS_REFUSED`。先 `setup_broker --verify` 再重跑。
  （历史原话，坑没消失，只是变细了：现在账号按 **mode** 发，12 个 `ci_agent_<stage>_<mode>`，少任何一个，
  表现是那个进程启动**第一步**——`declare_queue(passive=True)`——就 403，而不是撑到第一次投递。
  排查时按 mode 逐个核对账号，别按 stage 猜。）
* **k8s 里的旧 Deployment 会与本机栈抢同一个 vhost**：`q.agent.*` 出现 `consumers=2`，
  旧代码收到新 payload 直接 nack，表现为「triage 消息秒进 DLQ、task 卡在 created」。
  本机演练前先 `kubectl -n ci-triage scale deploy --all --replicas=0`，演练完再按新镜像恢复。
* **`workflows` 表只 upsert 会留旧 key**：计划改名（`s1_lite`→`s1_observe_only` 等）后
  `/api/workflows` 仍返回旧行。启动时 `db.prune_workflows(keep)` 清掉 `source='file'` 的残留。
* **console script 不能直接指向协程**：`ci-selfcheck = "...:main"` 而 `main` 是 `async def`，
  调用后只拿到一个 coroutine、静默退出且退出码 0。入口必须包 `asyncio.run`（现为 `:cli`）。
* **夹具名必须与 `mock_scenario` 同名**：`needs_info` / `insufficient` / `reject` 这类场景
  若没有同名 reviewer 夹具，会回落 `default`（闸门全部 approve），场景语义静默丢失。
* **step 超时与夹具 sleep 要对齐**：`s2_full` 的 `e1` 是 `timeout_s: 60`，
  复现夹具的 `sleep_s` 必须 > 60（现 75）才演示得出超时。
* **分诊置信度阈值 0.70**：`environment` 类根因原先给 0.68，会被闸门 1 判 `triage_confident` 失败；
  现调为 0.72。低置信语义由 `unknown`（0.30）专门演示。
* **`run_local.sh` 的 cleanup trap 会连带杀掉 12 个 Agent 进程**：脚本退出（含被终端信号带走）时
  `trap cleanup EXIT INT TERM` 按 `$LOG_DIR/*.pid` 逐个 kill 并删 pid 文件。症状是编排层还活着、
  `/healthz` 也 200，但每次扫描都 `blocked` 且错误是「等待 monitor 结果超过 30.0s」（`q.agent.monitor.scan`
  没有消费者）。常驻演练请用 `setsid nohup` 单独起 13 个进程，并用 `curl :8101..8112/healthz` 核对。
* **信封没有顶层 `mode` 字段**：`payload.mode` 才是分支。`publish_command_only` 曾用
  `env.get("mode")` 拼 routing key，恒定退化成 `ci.cmd.<stage>.run`，
  导致 DLQ 的 `original_routing_key` 丢失分支信息（现取 `payload.mode`）。
  拆分后这类错误当场就能抓到：`ci.cmd.<stage>.run` 没有任何绑定，`mandatory=True` 直接退回，
  死信台账写 `unroutable_command`——不会再悄悄跑成"看不出走了哪条分支"。
* **ConfigMap 与代码默认值漂移会把长计划整个打死**：`deploy/k8s/00-infra.yaml` 的
  `MAX_PLAN_STEPS` 曾钉在 8（6-Agent 时代），而新 `s2_full` 有 11 步 → 集群里每条 task 报
  `plan_validation_failed: V1 steps 数量 11 不在 [1,8]` 并直接 blocked，
  本机却因为不吃 ConfigMap（代码默认 24）43 项集成测试全绿——**症状就是"本机全绿、线上全红"**。
  现在 `deploy.sh` 第 1 步会比较「ConfigMap 上限 vs 最长内置 workflow 步数」，小了就拒绝部署；
  同一段还比对 ConfigMap/Secret 的 resourceVersion，变了主动 `rollout restart`
  （否则改了上限或轮换口令，线上进程仍带着旧环境变量跑）。

* **`reviews` 表没有 `decision` 列**：`save_review` 只落 `verdict/reason_code/requested_info/checks/quality/loop_seq`。
  `decision=internal|external` 只在 `reviewer:gate1` 的 stage 输出（与 reporting 的入参）里，
  查库断言要从 `stage_runs.output` 取。

---

## 10. 验收结果（实测）

### 10.1 本轮：8 Agent 新模型（本机 9 进程）

> 本节是**队列按 mode 拆分之前**那一轮的真实验收记录，数字照当时口径原样保留；
> 现役口径见 §3（12 进程 / 对外 37 条 / broker 实际 39 条），拆分后的验收标准见 architecture/12 §7。

| 项 | 结果 |
|---|---|
| 离线自检 `ci-selfcheck` | **143 项断言全通过**（8 stage 剧本 / 12 个 mode / 19 份 ci_feed / 计划语义） |
| 状态机 `graph_smoke` | 13 个场景（观察 / 内部分支 / 外部分支 / 三闸门回炉 / reject / blocked / timeout / s3 / LLM） |
| 端到端 | 18 个 ci_feed 场景逐个 `POST /api/scan`，task 全部按 §6 的期望收敛 |
| 集成测试 | `pytest -m integration` **43 passed**（19 场景参数化 + 分支形态 + 三闸门 + 计划层 + 幂等/DLQ/重放 + API/UI） |
| 单文件 Agent demo | 未配 `AMQP_URL` 时 8 个 demo 一律打印配置指引并 rc=2；配上集群沙箱 vhost 后 `make demos-check` 8/8、`make demos` 8/8 全绿；`pytest tests/unit/test_demos_layout.py` 2 passed |
| 全自包含镜像 | `iqe-agent-orchestrator-allinone` 单容器 9 进程就绪（PG 17 / RabbitMQ 4.0.5）；`new_failure` 走完 triage→gate1→fix→verify→gate2→evidence→check→bisect→create→gate3→reporting |

扫 18 个场景（另含 1 次调度器自动扫描，共 19 次 `scan`）后直接查 Postgres：

```
scans 19 · cases 30 · stage_runs 178 · evidence 327 · plans 30 · reviews 42
<!-- 历史口径：这是 007 之前的实测计数，当时的台账表名是 cases；007 之后这张表叫 tasks -->
remediations 5 · verifications 16 · regressions 22 · tickets 11 · kb_entries 48
msg_dedup 178 · workflows 3 · dlq 0
```

* task 终态（历史台账名 `cases`）：`closed 25` / `closed_rejected 3`（insufficient / reject / unknown_low_confidence）/
  `blocked 2`（blocked_no_machine / timeout）。
* 计划来源：`workflow 28` / `llm 2`（其中 1 份被校验器拒绝后降级 `degraded=true`）。
* stage 结果（`stage:mode status=count`）：`monitor:scan 19`、`triage:classify 35`、
  `reviewer:gate1 26`、`reviewer:gate2 5`、`reviewer:gate3 11`、`remediation:fix 5`、
  `reproduction:evidence 11 done + 1 blocked + 2 late`、`reproduction:verify 5`、
  `regression:check 11`、`regression:bisect 11`、`ticketing:create 11`、`reporting.subtask 25`（这批行是 007 之前写的，库里当时存的 mode 值是历史值 `reporting.case`）。
* 闸门：`gate1 approve 18 / needs_info 5 / reject 3`；`gate2 approve 5`；`gate3 approve 11`。
* 工单：`created 10` + `linked_duplicate 1`（`duplicate_of=OST-2211`）。
* 星型拓扑：每个 `q.agent.*` 恰好 **1 个消费者**（本机栈），`q.dlq` 只有编排层 1 个消费者。

### 10.2 历史：6 Agent 时代（口径已变，仅作对照）

上一版模型（Monitor / Triage / Reproduction / Ticket / Review / Reporting）在集群 7 个 Deployment 上跑过：

| 环境 | 命令 | 结果 |
|---|---|---|
| 本机 7 进程 | `pytest tests/integration/test_e2e_monitor_scenarios.py -q` | 42 passed in 217.65s |
| 集群内 7 Deployment（NodePort 30099） | 同上 | 43 passed in 243.97s |

那一轮的落库量（`truncate` 14 张业务表 + 11 个队列 purge 之后）：

```
scans 42 · cases 66 · stage_runs 349 · evidence 677 · plans 67 · reviews 64
<!-- 历史口径：007 之前的实测计数，当时的台账表名是 cases；007 之后叫 tasks -->
tickets 39 · dlq 1 · msg_dedup 351 · daily_reports 1 · workflows 4 · checkpoints 943
```

> 对照时注意：`ticket 64 done` / `review 64 done` / DLQ 原始 rk `ci.cmd.review.run` /
> `workflows 4` 都是旧口径。新模型下应分别为 `ticketing:create` / `reviewer:gate1|gate2|gate3`、
> `ci.cmd.reviewer.<mode>`、`workflows 3`。

### 10.3 当前线上镜像与回滚

```
tag     172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:20261126-0215-d1c0e0cf8854
digest  sha256:fc1c684caff48f47f4d85e516058135803bd2fd33adeebb672c02839acefdcc4   # 回滚锚点
上一版  sha256:5d26664a0b7cafac70b9ef3f7c088d1a6c956ea64414bc63567f196b4e20c2d8
```

> 该镜像是 **6 Agent 时代**构建的，与新代码不兼容：恢复 `ci-triage` 命名空间前必须先按新代码重新打镜像，
> 否则旧 Agent 会把新 payload 全部 nack 进 DLQ。回滚一个单元的写法：

```bash
kubectl -n ci-triage set image deployment/orchestrator app=172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator@sha256:<旧 digest>
kubectl -n ci-triage rollout status deployment/orchestrator
```

自检三件套（改代码后按顺序跑）：

```bash
$VENV -m iqe_agents.tools.selfcheck                  # deploy.sh 的第一步，不过就不部署
$VENV -m iqe_orchestrator.tools.api_contract_check   # /api/* 契约断言（空库 + 真实数据）
$VENV -m iqe_orchestrator.tools.graph_smoke          # 状态机与计划层
```
### 10.4 本轮：口令轮换 + 专属账号 + 镜像迁项目（2026-11-27）

| 项 | 结果 |
|---|---|
| 离线 | `pytest -m "unit or contract"` **62 passed**；`ci-selfcheck` 145 项；ruff / black / isort / `check_secrets.sh` 全绿 |
| 本机 9 进程（新口令） | `pytest -m integration` **43 passed** |
| 集群（镜像 `20261127-1141-5126ec0-1f0777a47a23`） | `pytest -m integration` **43 passed**（先红后绿：修掉 `MAX_PLAN_STEPS` 漂移，见第 9 节） |
| 回滚锚点 digest | `sha256:604b6b0643449d6e953bdf421d35d07a4d42962c0db2ae6d49d592b0188afcc5` |
| MQ 口令轮换 | 9 个账号已改；实测新口令可连、**旧口令 `ACCESS_REFUSED`**；删除旧阶段遗留的 `ci_agent_review` / `ci_agent_ticket` |
| Postgres 专属角色 | `ci_triage_app` 拥有 `ci_triage` 库 19 表 + 5 序列，DDL 与读写实测通过；业务不再引用 `postgres` 超户 |
| Harbor | 私有项目 `iqe-agent-orchestrator` + 项目级 robot 实测推送 / 节点拉取成功；闲置 robot 已删 |


---

## 11. 凭据与账号

### 11.1 原则：业务只用专属账号

| 资源 | 运行时账号 | 谁拥有 | 共享超户是否参与运行 |
|---|---|---|---|
| Postgres `ci_triage` | `ci_triage_app`（该库 19 表 + 5 序列的 owner） | 本系统 | 否（`postgres` 仅建库时用） |
| RabbitMQ vhost `/ci` | `ci_orch` + `ci_agent_<stage>_<mode>` × 12，共 13 个账号（口令同源 `CI_APP_PASS`） | 本系统 | 否（`admin` 仅建账号时用） |
| Harbor 镜像 | `robot$iqe-agent-orchestrator+deploy`（仅本项目 push/pull） | 本系统 | 否（`admin` 仅建 robot 时用） |

好处是双向隔离：共享实例轮换超户口令不影响本系统；本系统轮换自己的口令也不影响
`deb-ci` / `ai-test-fw` / `hf_tracker` 等同集群服务。

### 11.2 一次性初始化（新环境照抄）

```bash
# Postgres：专属角色 + 该库所有权（库需已存在，或先用 PG_ADMIN 跑 ensure_database）
create role ci_triage_app login password <PG_APP_PASS>;   -- 值取自 deploy/secrets.env
grant connect, temporary on database ci_triage to ci_triage_app;
\c ci_triage
grant usage, create on schema public to ci_triage_app;
alter table public."<t>" owner to ci_triage_app;      -- 对每张表
alter sequence public."<s>" owner to ci_triage_app;   -- 对每个序列
alter default privileges in schema public grant all on tables to ci_triage_app;
alter default privileges in schema public grant all on sequences to ci_triage_app;
# 之后 $VENV -m iqe_orchestrator.migrate 用该角色即可自建缺失表

# RabbitMQ：幂等，直接跑（口令取 CI_APP_PASS，不回显）
$VENV -m iqe_orchestrator.tools.setup_broker --mgmt http://127.0.0.1:15672

# Harbor：私有项目 + 项目级 robot（注意本实例 ProjectReq 字段是 project_name）
curl -X POST -u admin:<admin> -H 'Content-Type: application/json' \
  -d '{"project_name":"iqe-agent-orchestrator","storage_limit":-1,"public":false}' \
  http://172.31.0.3:7777/api/v2.0/projects
curl -X POST -u admin:<admin> -H 'Content-Type: application/json' -d '{
  "name":"deploy","duration":-1,"level":"project",
  "permissions":[{"access":[{"resource":"repository","action":"push"},
                            {"resource":"repository","action":"pull"}],
                  "kind":"project","namespace":"iqe-agent-orchestrator"}]
}' http://172.31.0.3:7777/api/v2.0/robots     # secret 只在创建响应里出现一次
```

### 11.3 轮换步骤（改了口令只动这两个文件）

1. RabbitMQ：管理台 `PUT /api/users/<name>` 逐个改（13 个账号同一个口令：`ci_orch` + 12 个
   `ci_agent_<stage>_<mode>`），改完**必须**重启全部 13 个进程 /
   `kubectl -n ci-triage rollout restart deployment`，否则旧连接还能活、新连接全 403。
2. Postgres：`alter role ci_triage_app password '<new>'`，然后滚动重启。
3. Harbor：`POST /robots` 新建 robot → 改 `HARBOR_USER/HARBOR_PASS` → `deploy.sh` 会重建
   `harbor-pull` secret → 删掉旧 robot（别留闲置凭证）。
4. 更新 `deploy/secrets.env`（唯一明文处，600 权限、已 gitignore），并把它的新旧值都追加进
   `deploy/secret_denylist.txt`，让 `scripts/check_secrets.sh` 挡住再次写进仓库。

### 11.4 2026-11-27 轮换记录（遗留风险交底）

早期版本的 `scripts/check_secrets.sh` 把 4 个真实口令写进了脚本自身，随 `develop`/`main`/`feature/jsd_init`
推到 GitHub（历史提交 `e07a1e5` 及更早可见）。经确认**不改写历史**，改为轮换失效：

| 已泄露口令 | 处置 |
|---|---|
| 旧 MQ 应用口令（写在该脚本里的示例值） | 已轮换（9 个账号），旧口令实测 `ACCESS_REFUSED` |
| Harbor `admin` 默认口令 | 本系统改用项目级 robot，不再使用该账号；**admin 本身仍是默认口令，建议基础设施负责人尽快改** |
| Postgres `postgres` 超户 | 本系统改用 `ci_triage_app`；**超户口令未改**（实测 `deb-ci-leader`、`deb-ci-orchestrator`、`ai-test-fw`、`hf_tracker` 均在用它，直接改会连带打挂） |
| RabbitMQ `admin` | 同上，broker 被 `/`、`deb-ci` 等 vhost 共用，未改 |

> 交给基础设施负责人的动作：在维护窗口内轮换 `postgres` 超户、RabbitMQ `admin`、Harbor `admin`
> 三个共享口令，并同步各服务的连接配置；本系统无需改动（运行时不引用它们）。
> 另：GitHub 上该仓库若仍为私有，请确认访问面；历史里的口令虽已失效，仓库可见性仍建议复核。

---

## 12. 变更记录：mock agent 从 k8s 下线（2026-11-30）

**决定**：k8s 上不再部署 agent；后续 Agent 由各业务自主对接自己的实现。

| 项 | 结果 |
|---|---|
| 删除前快照 | jsd 机器 `/home/amd/.backups/ci-triage-agents-20261130/agent-*.yaml`（8 份，均可 `kubectl apply -f` 原样重建） |
| 停止过程 | 8 个 `agent-*` 先 `scale --replicas=0` → Pod 全消失、orchestrator 仍 `ready` → 再 `delete deployment`。**没有** per-agent Service，删除不影响任何服务发现 |
| 现状 | Namespace `ci-triage` = `deploy/orchestrator`（1/1）+ `svc/ci-triage-ui`（NodePort 30099） |
| 定时扫描 | `cm/ci-triage-config` 置 `SCHEDULER_ENABLED=false` 并 `rollout restart`；启动日志自证 `"scheduler_enabled": false`；`deploy/k8s/00-infra.yaml` 同步改，防下次部署把它刷回 `"true"` |
| 停机后验收 | `/healthz` `/readyz` `/ui/` `/ui/workflows` `/api/agents/contracts` `/metrics` 全 200；`/ui/` 仍 `cache-control: no-cache`；无 ERROR 级日志 |
| 残留数据 | **无垃圾数据**：停机前最后一轮定时扫描（`2026-11-30T07:54:16Z`）的 3 个 task 在 agent 还活着时已跑完并 `closed`（07:54:17–20）；停机与重启之后**没有任何新 task**。自证方式：重启于 `08:14:16Z`，若开关失效，`SCAN_STARTUP_DELAY_S=30` 会在 `08:14:46Z` 立刻建一批 task，而实际库里最新一条仍是 `07:54:16Z` |
| MQ 影响 | `q.agent.<stage>.<mode>` 不再有消费者；命令消息受 `TTL_MS=900000` 约束（15 分钟进 DLQ），不会无限堆积。（2026-11-30 当时还是 stage 级队列，此后已按 mode 拆分，见 architecture/12）Secret 键现为 `AMQP_ORCH` + 12 个 `AMQP_<STAGE>_<MODE>`，**继续生成**，业务对接要复用同一批 per-mode 队列与 `ci_agent_<stage>_<mode>` 账号（见 §3、§11） |
| 文档 | `deploy/k8s/21-agents.yaml` 头部标注「已下线 / 参考实现 / 勿 apply」；`AGENTS.md` §1 表格、§5.6、§6 坑表同步 |

未做（可选，需改代码 + 重新构建）：`orchestrator/scheduler.py:start()` 无条件起 `_daily_loop`，
`REPORT_AT`（18:00 UTC）每天仍会跑一次日报。该记录写时日报还是「发一条命令、无人消费」的洞；
`reporting.daily` 下线后日报改为编排层进程内自汇总落库、不经消息总线，"投出去没人接"这半已经没了，
要彻底停日报仍得把这个 loop 纳入开关控制。

演练要临时恢复 mock agent：`kubectl -n ci-triage apply -f deploy/k8s/21-agents.yaml`
（**注意**：会与业务自己的实现抢同一批 `q.agent.<stage>.<mode>` 队列，用完立刻删；
清单已是拆分后的 12 个 per-mode Deployment，apply 前确认 Secret 里 12 个 `AMQP_<STAGE>_<MODE>` 键都在，
缺键的 Pod 会 CreateContainerConfigError）。
