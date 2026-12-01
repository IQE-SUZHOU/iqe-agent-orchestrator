# IQE CI 失败分诊流水线（orchestrator + agents）

CI Staging 失败分诊的可运行实现：**1 个编排层**（Python + LangGraph）与 **12 个按 mode 拆分的 Mock Agent**（一 mode 一进程一队列对）。

> **动手前先读 [AGENTS.md](AGENTS.md)**：六条架构不变量、改契约/改接口的流程、已踩过的坑清单、以及协作硬约束。

业务口径来自总体流程图：**12 个阶段、两条分支、三道闸门**。阶段用 **12 个 mode** 承载——一 mode 一进程
（`AGENT_MODE` 认领，独占队列对 `q.agent.<stage>.<mode>` + `q.reply.<stage>.<mode>`），共 **13 个进程**（12 Agent + 1 编排层）：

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
                                                                              9 Reporting(case)
```

* **三道闸门**：闸门 1 决定走 internal 还是 external；闸门 2 复核「修复 + 验证」；闸门 3 复核工单。
  任一闸门都可以 `needs_info` / `rework` 回炉（jump 更早的 step，受 `MAX_REVIEW_LOOPS` 限制）或 `reject` 结案。
* **两条分支**：internal 走「自动修复 + 修复验证」，external 走「受控复现 + 回归判定 + 建单」，
  测试类失败（签名族 `test:*`）跳过受控复现，直接把取证合并进 5b。
* 知识库在 2（历史同类失败）、4a（修复方案）、6c（可疑补丁）三处检索，9 阶段回写。

Agent 业务是夹具驱动的 mock，但**消息拓扑、计划校验、分支路由、幂等、超时重试、闸门回炉、
DLQ、记账**都是真的。设计与取舍见 [`docs/architecture/`](docs/architecture/README.md)。

## 三个自包含子项目

仓库按交付边界拆成三个**自包含**子项目：`orchestrator/` 与 `agents/` 各有 `pyproject.toml`、
`src/`、`tests/`、`README.md`，可以单独安装、单独打镜像、单独发版；`web-ui/` 是 Node 子项目，
单独 `npm run build`，构建产物由编排层挂载到 `/ui/*`。

| 子项目 | 包名 | 入口 | 职责 |
|---|---|---|---|
| [`orchestrator/`](orchestrator/README.md) | `iqe-orchestrator` | `ci-orchestrator` / `ci-graph-smoke` / `ci-ui-check` / `ci-broker-setup` / `ci-db-migrate` | LangGraph 状态机、计划层（workflow 优先 + LLM 兜底）、按 step_id 的路由与分支跳转、Dispatch-Await 网关、HTTP API、Vue SPA 静态托管、迁移 |
| [`agents/`](agents/README.md) | `iqe-agents` | `ci-agent-{monitor,triage,reviewer,remediation,reproduction,regression,ticketing,reporting}` / `ci-selfcheck` | Agent 消费循环、契约校验、四层幂等、12 个 mode 的剧本与夹具（剧本包按 8 stage 分目录，进程按 mode 起：入口脚本 + `AGENT_MODE` 认领，共 12 个进程） |
| [`web-ui/`](web-ui/README.md) | `iqe-web-ui` | `npm run dev` / `npm run build` | Vue 3 + Naive UI 单页应用：总览 / Case 详情 / 编排计划 / 运行状态；只调 `/api/*` |

### 共享层：一份源码、两处副本

消息总线、DB、信封/幂等、契约、配置、路径、健康探针、日志、知识库这些底座代码在
`<子项目>/src/<pkg>/common/`。为满足「两个子项目完全独立」，**common 在每个子项目各存一份**：

* 唯一真源：`orchestrator/src/iqe_orchestrator/common/`
* 同步命令：`make sync-common`（`scripts/sync_common.sh`）
* 防漂移门禁：`tests/contract/test_common_parity.py` 对两份做 sha256 全量比对，CI 必跑

```text
.
├── orchestrator/                     # 子项目 1
│   ├── src/iqe_orchestrator/
│   │   ├── common/                   # 共享层副本（真源）
│   │   │   ├── bus.py db.py envelope.py contracts.py kb.py config.py paths.py health.py logs.py mock.py dates.py
│   │   │   ├── tools/{fingerprint,logdistiller}.py
│   │   │   └── data/{schemas,workflows,fixtures}/
│   │   ├── app.py graph.py plan.py dispatch.py scheduler.py scan.py reporting.py migrate.py main.py web.py
│   │   ├── migrations/  tools/  web_dist/（镜像内的前端构建产物）
│   └── tests/
├── agents/                           # 子项目 2
│   ├── src/iqe_agents/
│   │   ├── common/                   # 同一份共享层副本
│   │   ├── runtime.py                # Agent 消费循环 / Ctx / 契约校验
│   │   ├── {monitor,triage,reviewer,remediation,reproduction,regression,ticketing,reporting}/
│   │   ├── migrations/  tools/selfcheck.py
│   └── tests/
├── web-ui/                           # 子项目 3：Vue 3 + Naive UI SPA（Vite；dist 由编排层托管到 /ui/*）
│   ├── src/{main.ts router.ts App.vue api/ components/ pages/}
│   └── dist/                         # npm run build 产物
├── tests/                            # 跨子项目：unit / contract / integration
├── docs/                             # 架构文档与运行手册
├── deploy/                           # k8s 清单 + 部署脚本
├── scripts/                          # run_local / sync_common / check_secrets
├── pyproject.toml                    # 工作区：统一 lint/format/test 配置 + dev 依赖
├── Makefile
└── Dockerfile                        # node 阶段构建 web-ui/dist + 一个镜像装两个 Python 子项目（k8s 默认只跑编排层，Agent 进程默认在本地起）
```

## 快速开始

```bash
# 0) 安装（editable：两个 Python 子项目一起装）
make install-dev
# 0b) 前端构建（Vue SPA，产物 web-ui/dist 由编排层挂载到 /ui/*）
make web-ui

# 1) 中间件（复用集群已有 RabbitMQ / Postgres；幂等）
export PG_DSN='postgresql://postgres:<pass>@10.96.75.0:5432/ci_triage'
ci-broker-setup --mgmt http://127.0.0.1:15672
ci-db-migrate

# 2) 起 13 个进程（1 编排 + 12 个 mode Agent），连集群中间件
bash scripts/run_local.sh

# 3) UI / API
open http://127.0.0.1:8080/ui/        # Vue SPA：Case 列表 / 计划 / 实时进度（需先 make web-ui）
curl -s http://127.0.0.1:8080/api/scenarios | python -m json.tool

# 4) 端到端验收（需要上面的栈在跑）
ORCH_BASE_URL=http://127.0.0.1:8080 PG_DSN="$PG_DSN" pytest -m integration
```

改代码后先跑（前两行完全离线；后两行只要一个 Postgres 存 checkpoint，不连 MQ）：

```bash
make test                     # 单元 + 契约（共享层一致性 / 计划 schema / 计划语义）
make selfcheck                # 8 stage / 12 mode 的行为断言（143 项）+ 19 份 CI feed + 计划夹具
PG_DSN=... make smoke         # 编排层状态机（FakeGateway + Postgres checkpointer）
PG_DSN=... make ui-check      # /api/* 契约断言：真实数据 + 空库合成数据各跑一遍
```

## 单文件 Agent demo（给接入人员）

`demos/` 按 **Agent** 组织，8 个目录各一个 `demo.py`：

```bash
export AMQP_URL='amqp://ci_demo:<口令>@10.100.200.12:5672/ci-demo'  # 必配，没配会提示并退出 2
make demos-check                                            # 8 个 Agent 只验 MQ 配置 / 连通 / 权限
make demos                                                  # 8 个 Agent 默认场景各跑一遍全链路
python demos/07-ticketing/demo.py --list                    # 列 mode / step / mock 步骤（唯一不需要 MQ 的入口）
python demos/07-ticketing/demo.py                           # 全链路：本进程既是消费端也是编排层
python demos/07-ticketing/demo.py --serve                   # 真订阅 ci.cmd.ticketing.#
python demos/07-ticketing/demo.py --send --scenario duplicate    # 只发命令，看 result 回来
```

MQ 地址只认 `--amqp` / `AMQP_URL`：两个都没配就打印配置指引并退出 2，不会静默去连某个默认 broker（`--list` 不需要 MQ；口令与沙箱 vhost 见下）。

每个文件**自包含**：信封校验、十步流程、收发端、夹具与 mock 算法全在里面，不 import 仓库模块、
不读 `input.json`，除 `aio_pika` 只用标准库 —— 单独拷走就能跑。契约（入参/出参必填字段）内联在
文件第 0 段；真源仍是 `agents/src/iqe_agents/common/data/schemas/stage-contracts.json`，
业务判定仍由 `make selfcheck`（8 Agent × 13 mode / 145 断言）覆盖。
结构、跑法与坑见 [`demos/README.md`](demos/README.md)。

## 计划层（编排的核心）

```text
触发信息（signal / job / signature）
        │
        ├─ 命中 registry（common/data/workflows/*.yaml）──→ 实例化 plan.yaml（source=workflow，零 LLM）
        └─ 未命中 ────────────────────────────────────────→ LLM 写同构 plan.yaml（source=llm）
                                                              │
                        safe_load → JSON Schema → V0–V9 校验 ─┘
                                     │
                    step / cursor 确定性推进（执行期零模型调用）
                                     │
                    非法/超时 → 带错误重试 1 次 → degraded 内置安全网
```

* 分支用 `next` 表达（闸门 1 的 internal/external、非回归跳过 6c），回炉用 `jump`（只能指向更早的 step）；
  校验器 V9 强制闸门 1 双路由、闸门 2/3 的 approve 路由与 5b 的两条出口闭合，否则计划无法执行。
* step 输出按 **step_id** 存放：reviewer 在同一张计划里跑三道闸门，按 stage 存会互相覆盖。
* 人工编排 = 写 `workflows/<key>.yaml`；LLM 编排 = 写 `plans/<case_id>/<plan_id>.yaml`，
  两者**同一 schema、同一校验器、同一执行器**；执行期不调用模型。

## 部署

```bash
bash deploy/deploy.sh     # selfcheck → 打镜像 → 推 Harbor → 建 Secret → apply → 等 rollout
```

k8s 默认只部署 **1 个 `orchestrator` Deployment**（`00-infra` + `20-orchestrator`）；**Agent 的 12 个
mode 进程不上 k8s**，本地用 `run_local.sh` 起——`k8s/21-agents.yaml`（`tools/gen_agents_yaml.py` 按
bus-queues.json 生成的 per-mode 参考清单）只留档、勿 apply，否则 mock 消费者会和业务实现抢同一批队列。
只复用集群现有 `infra-database/{rabbitmq,postgres}`。细节与踩坑记录见 [`docs/operations.md`](docs/operations.md)。

另有**全自包含演示镜像**（Postgres + RabbitMQ + 编排层 + 12 个 mode Agent 共 13 个进程装进一个容器），
用于没有中间件的机器上「一条命令看完整流水线」：

```bash
bash deploy/build_allinone.sh                    # 构建并推 Harbor：iqe-agent-orchestrator/iqe-agent-orchestrator-allinone
docker run -d -p 18080:8080 <image>              # 起 PG/MQ/13 进程，等 /readyz
curl -s -XPOST localhost:18080/api/scan -H 'content-type: application/json' \
  -d '{"scenario":"new_failure","wait":true}'
```

配套清单 `deploy/k8s/30-allinone.yaml` 是参考件（**未 apply**：集群已有 `infra-database`，
两套 broker 会抢 `q.agent.*`）。说明见 [`deploy/allinone/README.md`](deploy/allinone/README.md)。

> 注意：队列按 mode 拆分后 allinone 入口脚本已改为 13 进程口径，Harbor 上的镜像需要重新
> `build_allinone.sh` 构建并重跑验收（旧的「9 进程 /healthz 全绿」实测记录属于拆分前）。

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/architecture/README.md`](docs/architecture/README.md) | 架构文档索引 |
| [`docs/architecture/01-架构总览.md`](docs/architecture/01-架构总览.md) | 12 阶段两分支三闸门、拓扑、状态机、设计原则 |
| [`docs/architecture/02-消息总线与消息契约.md`](docs/architecture/02-消息总线与消息契约.md) | exchange/queue/routing key（一 mode 一队列对，对外合同 25 条）、信封、幂等、DLQ |
| [`docs/architecture/03-编排层LangGraph设计.md`](docs/architecture/03-编排层LangGraph设计.md) | 计划层、Validator V0–V9、分支/回炉、恢复重放 |
| [`docs/architecture/04-Mock-Agent设计.md`](docs/architecture/04-Mock-Agent设计.md) | 12 个 mode（8 stage 剧本包）的剧本、夹具、契约 |
| [`docs/architecture/05-数据模型与部署演示.md`](docs/architecture/05-数据模型与部署演示.md) | 表的写权分工、演示流程、部署 |
| [`docs/architecture/06-边界与待确认.md`](docs/architecture/06-边界与待确认.md) | 不做清单、风险、待定项 |
| [`docs/architecture/00-代码结构与拆分.md`](docs/architecture/00-代码结构与拆分.md) | 设计条目 ↔ 代码位置、拆分与同步规则 |
| [`docs/operations.md`](docs/operations.md) | 运行手册：场景表、权限矩阵、验收数据、踩坑 |
| [`demos/README.md`](demos/README.md) | 8 个 Agent 的单文件 demo：十步流程、夹具、失败语义与坑 |
